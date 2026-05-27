import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestRegressor
import joblib

# 1. ĐỌC DỮ LIỆU
print("--- Đang xử lý dữ liệu HEMS... ---")
df = pd.read_csv('HEMS_dataset.csv')

# 2. XỬ LÝ TIMESTAMP (Feature Engineering)
# Chuyển đổi cột string sang dạng datetime để máy hiểu
# format='%d-%m-%Y %H:%M' dựa trên dữ liệu bạn gửi (01-01-2025 00:00)
df['dt'] = pd.to_datetime(df['timestamp'], dayfirst=True)

# Trích xuất đặc trưng quan trọng:
df['feat_month'] = df['dt'].dt.month  # Tháng (1-12): Để biết mùa
df['feat_hour']  = df['dt'].dt.hour   # Giờ (0-23): Để biết sáng/chiều

# 3. CHỌN CỘT INPUT (Thêm Month và Hour vừa tạo)
features = ['outdoor_temp_C', 'solar_irradiance_Wm2', 'humidity_pct', 'feat_hour', 'feat_month']
target = 'pv_generation_kW'

df_clean = df[features + [target]].dropna()

print(f"--- Đang train với {len(df_clean)} dòng dữ liệu... ---")

# 4. HUẤN LUYỆN
X = df_clean[features]
y = df_clean[target]

X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

# Model mạnh (200 cây)
model = RandomForestRegressor(n_estimators=200, random_state=42, n_jobs=-1)
model.fit(X_train, y_train)

# 5. ĐÁNH GIÁ KẾT QUẢ
score = model.score(X_test, y_test)
print(f"ĐỘ CHÍNH XÁC (R^2): {score:.4f}")
# Mong đợi: > 0.90 (90%)

joblib.dump(model, 'hems_solar_model_pro.pkl')
print("Đã lưu model 'hems_solar_model_pro.pkl'")