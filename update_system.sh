#!/bin/bash

echo "========================================"
echo "KHỞI ĐỘNG HỆ THỐNG SMART HOME"
echo "========================================"

# --- CHUẨN BỊ MÔI TRƯỜNG ---
cd ~/hems_project
source hems_env/bin/activate
echo "Đã kích hoạt môi trường ảo hems_env."

# --- BƯỚC 1: DỌN DẸP TIẾN TRÌNH CŨ ---
echo "[1/5] Đang dọn dẹp các tiến trình hệ thống cũ..."
pkill -f BackgroundWorker.py 2>/dev/null
pkill -f SystemControl.py 2>/dev/null
sleep 2 # Chờ 2 giây để nhả RAM an toàn

# --- BƯỚC 2: HUẤN LUYỆN LẠI MÔ HÌNH AI ---
echo "[2/5] Đang huấn luyện lại AI dự báo (rfmodel.py)..."
echo "Vui lòng chờ, quá trình này có thể mất vài phút..."
python3 rfmodel.py
if [ $? -ne 0 ]; then
    echo "[LỖI] Huấn luyện AI thất bại! Hãy kiểm tra file rfmodel.py"
    exit 1
fi
echo "Huấn luyện AI thành công! Đã cập nhật file model .pkl mới."

# --- BƯỚC 3: BIÊN DỊCH C++ ---
echo "[3/5] Đang biên dịch thuật toán NSGA-II..."
g++ -O2 -std=c++17 nsga.cpp -o nsga
if [ $? -ne 0 ]; then
    echo "[LỖI] Biên dịch C++ thất bại! Hãy kiểm tra file nsga.cpp"
    exit 1
fi
echo "Biên dịch thành công!"

# --- BƯỚC 4: KHỞI ĐỘNG WORKER (CHẠY NGẦM) ---
echo "[4/5] Đang đánh thức Background Worker..."
nohup python3 -u BackgroundWorker.py > worker_log.txt 2>&1 &
echo "Đã chạy ngầm Worker (Log: worker_log.txt)."

# --- BƯỚC 5: KHỞI ĐỘNG CONTROL (CHẠY NGẦM) ---
echo "[5/5] Đang khởi động System Control..."
nohup python3 -u SystemControl.py > system_log.txt 2>&1 &
echo "Đã chạy ngầm System Control (Log: system_log.txt)."

echo "========================================"
echo "HOAN TAT! HE THONG DA DUOC LAM MOI VA DANG