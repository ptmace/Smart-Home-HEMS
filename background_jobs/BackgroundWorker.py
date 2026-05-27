import subprocess
import time
import os
from datetime import datetime

import subprocess
import time
import os
from datetime import datetime

# ================= CONFIGURATION =================
# Đường dẫn tới file chạy thật (Production)
PROD_PARETO = "pareto_results.json"
PROD_MODEL = "hems_solar_model_pro.pkl"

# Đường dẫn tới file tạm (Temporary)
TEMP_PARETO = "pareto_temp.json"
TEMP_MODEL = "hems_solar_model_temp.pkl"

# Cấu hình chu kỳ chạy (Ví dụ: Chạy mỗi 7 ngày = 7 * 24 * 3600 giây)
# Để test, bạn có thể đổi thành 300 giây (5 phút)
RUN_INTERVAL_SEC = 7 * 24 * 3600
# =================================================

def run_nsga_ii():
    print(f"[{datetime.now()}] Bắt đầu chạy NSGA-II (C++)...")
    try:
        # Gọi file chạy C++ BÌNH THƯỜNG (không dùng > hay stdout gì cả)
        subprocess.run(["./background_jobs/nsga"], check=True)

        # Lúc này, C++ đã tự sinh ra file 'pareto_temp.json'
        # Thực hiện Hoán đổi nguyên tử (Atomic Swap) để báo cho SystemControl biết
        os.replace("pareto_temp.json", "pareto_results.json")
        print(f"[{datetime.now()}] Đã cập nhật xong {PROD_PARETO}!")

    except Exception as e:
        print(f"[LỖI] {e}")
def train_random_forest():
    print(f"[{datetime.now()}] Bắt đầu train lại Random Forest...")
    try:
        # Gọi script python train model (Giả sử bạn có file train_model.py)
        # Trong file train_model.py, nhớ lưu model ra tên hems_solar_model_temp.pkl nhé!
        subprocess.run(["python3", "background_jobs/rfmodel.py"], check=True)

        # Nếu train thành công, thực hiện Hoán đổi nguyên tử
        if os.path.exists(TEMP_MODEL):
            os.replace(TEMP_MODEL, PROD_MODEL)
            print(f"[{datetime.now()}] Đã ghi đè {PROD_MODEL} thành công (Atomic Swap)!")
        else:
            print("[LỖI] Không tìm thấy file Model tạm sau khi train.")

    except subprocess.CalledProcessError as e:
        print(f"[LỖI CRITICAL] Train RF thất bại: {e}. Hủy bỏ cập nhật Model.")
    except Exception as e:
        print(f"[LỖI] {e}")

def main():
    print("Khởi động Hệ thống Background Worker (Chạy C++ & RF định kỳ)...")

    while True:
        # 1. Chạy tiến trình nặng (Heavy-lifting)
        run_nsga_ii()
        train_random_forest()

        # 2. Ngủ chờ tới chu kỳ tiếp theo
        print(f"[{datetime.now()}] Hoàn tất. Đi ngủ trong {RUN_INTERVAL_SEC} giây...\n")
        time.sleep(RUN_INTERVAL_SEC)

if __name__ == "__main__":
    main()