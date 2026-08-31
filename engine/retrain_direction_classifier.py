"""
RETRAIN DIRECTION CLASSIFIER v4 - Stacking Ensemble + Calibration
===================================================================
SPEC v2.1: Train 4 base models + LogisticRegression meta + Calibration.

Pipeline:
  1. Extract 9 features from OHLCV
  2. Label: 3-class (TANG/NGANG/GIAM) based on configurable thresholds
  3. Train LightGBM, XGBoost, CatBoost, RandomForest (balanced data)
  4. Train Stacking meta (LogisticRegression) on base model outputs
  5. Calibrate probabilities (Platt Scaling)

Output (direction_models/):
  {SYM}_scaler.pkl          StandardScaler
  {SYM}_lgb_clf.pkl         LightGBM
  {SYM}_xgb_clf.pkl         XGBoost
  {SYM}_cb_clf.pkl          CatBoost
  {SYM}_rf_clf.pkl          RandomForest
  {SYM}_meta_clf.pkl        LogisticRegression (Stacking)
  {SYM}_calib_clf.pkl       CalibratedClassifierCV
"""
import os, sys, pickle, warnings, json
import numpy as np
import pandas as pd
warnings.filterwarnings('ignore')
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from direction_classifier import _compute_features, MODEL_DIR, MODEL_FILE_KEYS, label_return

# === CONFIG ===
LOOKAHEAD_DAYS = 5           # Forward window for labeling
TIMEFRAME = 'weekly'         # Threshold set
# FIX (2026-08-07): Thêm SOL — trước đây SOL bị loại khỏi danh sách train nên
# direction_models/ không có model cho SOL → ML direction luôn NONE cho SOL.
SYMBOLS_TO_TRAIN = ['BTC-USD', 'ETH-USD', 'SOL-USD']

print("=" * 70)
print("RETRAIN v4 - Stacking Ensemble + Calibration")
print("=" * 70)

# Check packages
try:
    from lightgbm import LGBMClassifier; print("✅ LightGBM")
except ImportError:
    LGBMClassifier = None; print("❌ LightGBM")

try:
    from xgboost import XGBClassifier; print("✅ XGBoost")
except ImportError:
    XGBClassifier = None; print("❌ XGBoost")

try:
    from catboost import CatBoostClassifier; print("✅ CatBoost")
except ImportError:
    CatBoostClassifier = None; print("❌ CatBoost")

try:
    from sklearn.ensemble import RandomForestClassifier; print("✅ RandomForest")
except ImportError:
    RandomForestClassifier = None; print("❌ RandomForest")

from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.calibration import CalibratedClassifierCV
from sklearn.model_selection import StratifiedKFold

# FIX (2026-08-07): history_all.csv chỉ có ~270 dòng/coin (SOL chỉ 48!) → không
# đủ train direction classifier. Dùng yfinance lấy 3 năm dữ liệu daily thay thế.
try:
    import yfinance as yf
    _hist_frames = []
    for _s in SYMBOLS_TO_TRAIN:
        try:
            _df = yf.download(_s, period='3y', interval='1d', auto_adjust=False, progress=False)
            if _df is not None and not _df.empty:
                if isinstance(_df.columns, pd.MultiIndex):
                    _df.columns = [c[0] for c in _df.columns]
                _tmp = _df[['Close', 'High', 'Low', 'Volume']].copy()
                _tmp['symbol'] = _s
                _tmp['date'] = _tmp.index
                _tmp = _tmp.reset_index(drop=True)
                _hist_frames.append(_tmp)
                print(f"  yfinance {_s}: {len(_tmp)} rows")
        except Exception as _e:
            print(f"  yfinance {_s} FAIL: {_e}")
    if _hist_frames:
        hist = pd.concat(_hist_frames, ignore_index=True)
    else:
        hist = pd.read_csv(r'e:\crypto\data\history_all.csv')
        hist.rename(columns={'Date': 'date', 'Close': 'close'}, inplace=True)
        hist['date'] = pd.to_datetime(hist['date'])
        hist = hist.sort_values(['symbol', 'date']).reset_index(drop=True)
except Exception as _yf_err:
    print(f"yfinance fetch failed: {_yf_err}, fallback history_all.csv")
    hist = pd.read_csv(r'e:\crypto\data\history_all.csv')
    hist.rename(columns={'Date': 'date', 'Close': 'close'}, inplace=True)
    hist['date'] = pd.to_datetime(hist['date'])
    hist = hist.sort_values(['symbol', 'date']).reset_index(drop=True)

# Đảm bảo cột chuẩn: date, symbol, Close/High/Low/Volume (chữ hoa) cho phần train
if 'close' in hist.columns and 'Close' not in hist.columns:
    hist = hist.rename(columns={'close': 'Close'})

# Chuẩn hóa tất cả cột giá trị số (yfinance để float, history_all.csv để string)
for _col in ['Close', 'High', 'Low', 'Volume']:
    if _col in hist.columns:
        hist[_col] = pd.to_numeric(hist[_col], errors='coerce')

for sym in SYMBOLS_TO_TRAIN:
    print(f"\n{'=' * 50}")
    print(f">>> {sym}")
    print('=' * 50)

    sym_hist = hist[hist['symbol'] == sym].copy()
    sym_hist = sym_hist.dropna(subset=['Close', 'High', 'Low']).sort_values('date').reset_index(drop=True)
    X_list, y_list = [], []
    n = len(sym_hist)

    for i in range(60, n - LOOKAHEAD_DAYS):
        df_slice = sym_hist.iloc[:i + 1].copy()
        for c in ['Close', 'High', 'Low', 'Volume']:
            if c in df_slice.columns:
                df_slice[c] = pd.to_numeric(df_slice[c], errors='coerce')
        df_slice = df_slice.dropna(subset=['Close', 'High', 'Low'])
        if len(df_slice) < 50:
            continue
        feats = _compute_features(df_slice)
        if np.all(feats == 0):
            continue
        ret = (sym_hist['Close'].iloc[i + LOOKAHEAD_DAYS] / sym_hist['Close'].iloc[i]) - 1
        label = label_return(ret, TIMEFRAME)
        X_list.append(feats)
        y_list.append(label)

    X = np.array(X_list)
    y = np.array(y_list)

    print(f"  Samples: {len(X)} | GIAM={np.sum(y==0)} NGANG={np.sum(y==1)} TANG={np.sum(y==2)}")
    if len(np.unique(y)) < 3 or len(X) < 50:
        print("  ❌ Not enough classes, skip"); continue

    # Balance dataset
    min_count = min(np.sum(y == c) for c in [0, 1, 2])
    balanced_idx = []
    for c in [0, 1, 2]:
        idx = np.where(y == c)[0]
        if len(idx) > min_count:
            idx = np.random.choice(idx, min_count, replace=False)
        balanced_idx.extend(idx)
    balanced_idx = np.array(balanced_idx)
    np.random.shuffle(balanced_idx)
    X_bal = X[balanced_idx]
    y_bal = y[balanced_idx]
    print(f"  Balanced: {len(X_bal)} ({min_count}/class)")

    # Scale
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X_bal)

    # Save scaler
    safe_sym = sym.replace('-', '_').upper()
    base_path = os.path.join(MODEL_DIR, safe_sym)
    with open(base_path + '_scaler.pkl', 'wb') as f:
        pickle.dump(scaler, f)

    # ── Train base models ──
    model_builders = {}

    if LGBMClassifier is not None:
        model_builders['lgb'] = LGBMClassifier(
            n_estimators=300, max_depth=4, learning_rate=0.05,
            num_leaves=15, subsample=0.7, colsample_bytree=0.7,
            reg_alpha=0.5, reg_lambda=1.0, min_child_samples=10,
            class_weight='balanced', random_state=42, n_jobs=-1, verbose=-1)

    if XGBClassifier is not None:
        model_builders['xgb'] = XGBClassifier(
            n_estimators=200, max_depth=3, learning_rate=0.05,
            subsample=0.7, colsample_bytree=0.7,
            reg_alpha=0.5, reg_lambda=1.0, min_child_weight=3,
            gamma=0.1, eval_metric='mlogloss',
            use_label_encoder=False, random_state=42, n_jobs=-1)

    if CatBoostClassifier is not None:
        model_builders['cb'] = CatBoostClassifier(
            iterations=300, depth=4, learning_rate=0.05,
            l2_leaf_reg=1.0, border_count=64,
            random_seed=42, verbose=0, thread_count=-1)

    if RandomForestClassifier is not None:
        model_builders['rf'] = RandomForestClassifier(
            n_estimators=200, max_depth=8, min_samples_leaf=5,
            max_features='sqrt', class_weight='balanced',
            random_state=42, n_jobs=-1)

    # Cross-validation
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    final_models = {}

    for mkey, model in model_builders.items():
        cv_scores = []
        for train_idx, test_idx in skf.split(X_bal, y_bal):
            X_tr, X_te = X_bal[train_idx], X_bal[test_idx]
            y_tr, y_te = y_bal[train_idx], y_bal[test_idx]
            s = StandardScaler()
            m = model.__class__(**model.get_params())
            m.fit(s.fit_transform(X_tr), y_tr)
            cv_scores.append((m.predict(s.transform(X_te)) == y_te).mean())

        name = mkey.upper()
        print(f"  {name:12s} CV: {np.mean(cv_scores)*100:.1f}% (+/- {np.std(cv_scores)*100:.1f}%)")

        # Train on full data
        m = model.__class__(**model.get_params())
        m.fit(X_scaled, y_bal)
        final_models[mkey] = m
        mp = base_path + MODEL_FILE_KEYS[mkey]
        with open(mp, 'wb') as f:
            pickle.dump(m, f)

        # Evaluate
        preds = m.predict(X_scaled)
        acc = (preds == y_bal).mean()
        dist = f"G={np.sum(preds==0)} N={np.sum(preds==1)} T={np.sum(preds==2)}"
        print(f"  {name:12s} Train: {acc*100:.1f}% | {dist}")

    # ── Stacking Meta (LogisticRegression) ──
    print(f"\n  --- Training Stacking Meta ---")
    # Generate base model predictions as features
    meta_X = np.column_stack([
        m.predict_proba(X_scaled) for m in final_models.values()
    ])
    # Average the 3 probas per model → flatten: (n_samples, n_models*3)
    meta_X_flat = np.hstack([
        m.predict_proba(X_scaled) for m in final_models.values()
    ])

    meta_model = LogisticRegression(
        solver='lbfgs', C=1.0, max_iter=1000, random_state=42,
    )

    # CV for meta
    meta_cv = []
    for train_idx, test_idx in skf.split(meta_X_flat, y_bal):
        m = LogisticRegression(solver='lbfgs', C=1.0, max_iter=1000, random_state=42)
        m.fit(meta_X_flat[train_idx], y_bal[train_idx])
        meta_cv.append((m.predict(meta_X_flat[test_idx]) == y_bal[test_idx]).mean())
    print(f"  META(LR)   CV: {np.mean(meta_cv)*100:.1f}% (+/- {np.std(meta_cv)*100:.1f}%)")

    meta_model.fit(meta_X_flat, y_bal)
    meta_preds = meta_model.predict(meta_X_flat)
    meta_acc = (meta_preds == y_bal).mean()
    meta_dist = f"G={np.sum(meta_preds==0)} N={np.sum(meta_preds==1)} T={np.sum(meta_preds==2)}"
    print(f"  META(LR)   Train: {meta_acc*100:.1f}% | {meta_dist}")

    with open(base_path + MODEL_FILE_KEYS['meta'], 'wb') as f:
        pickle.dump(meta_model, f)

    # ── Probability Calibration (Platt Scaling - CalibratedClassifierCV) ──
    print(f"\n  --- Training Calibration ---")
    calib_model = CalibratedClassifierCV(
        LogisticRegression(solver='lbfgs', C=1.0, max_iter=1000, random_state=42),
        method='sigmoid', cv=3,
    )
    calib_model.fit(meta_X_flat, y_bal)
    calib_probas = calib_model.predict_proba(meta_X_flat)
    calib_preds = np.argmax(calib_probas, axis=1)
    calib_acc = (calib_preds == y_bal).mean()
    print(f"  CALIB      Train: {calib_acc*100:.1f}%")

    # Check calibration: are probabilities well-distributed?
    print(f"  Calibration check:")
    for i, name in enumerate(['GIAM', 'NGANG', 'TANG']):
        mask = y_bal == i
        if mask.sum() > 0:
            avg_prob = calib_probas[mask, i].mean()
            print(f"    {name:6s}: avg predicted prob = {avg_prob:.3f} (ideal: ~{mask.mean():.3f})")

    with open(base_path + MODEL_FILE_KEYS['calib'], 'wb') as f:
        pickle.dump(calib_model, f)

    # ── Feature importance (LightGBM) ──
    if 'lgb' in final_models:
        fi = final_models['lgb'].feature_importances_
        feat_names = ['Ret1d', 'Ret5d', 'Ret20d', 'RSI14', 'MACD', 'BB%B', 'VolRatio', 'ATR/Close', 'Close/SMA50']
        top5 = sorted(zip(feat_names, fi), key=lambda x: -x[1])[:5]
        print(f"\n  LightGBM top5: {', '.join(f'{n}({v})' for n,v in top5)}")

    print(f"  ✅ {sym}: {len(final_models)} base + meta + calib = {len(final_models)+2} models")

print(f"\n{'=' * 70}")
print("DONE! ALL MODELS RETRAINED WITH STACKING + CALIBRATION")
print("=" * 70)
