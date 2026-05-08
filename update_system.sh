#!/bin/bash

echo "========================================"
echo "KHỞI ĐỘNG HỆ THỐNG SMART HOME"
echo "========================================"

# --- BƯỚC 1: BIÊN DỊCH C++ TỰ ĐỘNG ---
echo "[1/3] Đang biên dịch thuật toán NSGA-II..."
g++ -O2 -std=c++17 nsga.cpp -o nsga

# Kiểm tra xem biên dịch có bị lỗi syntax không
if [ $? -ne 0 ]; then
    echo "[LỖI] Biên dịch C++ thất bại! Hãy kiểm tra lại file nsga.cpp"
    exit 1 # Lỗi thì dừng luôn, không chạy hệ thống nữa
fi
echo "Biên dịch thành công!"

# --- BƯỚC 2: KHỞI ĐỘNG NGƯỜI NẤU (CHẠY NGẦM) ---
echo "[2/3] Đang đánh thức Background Worker..."
# Tắt hết các Worker cũ đang chạy ngầm (để tránh bị nhân bản nếu chạy main.sh nhiều lần)
pkill -f BackgroundWorker.py 2>/dev/null
# Chạy Worker mới
nohup python background_jobs/BackgroundWorker.py > worker_log.txt 2>&1 &
WORKER_PID=$!
echo "Đã chạy ngầm (PID: $WORKER_PID)."

# --- BƯỚC 3: KHỞI ĐỘNG NGƯỜI ĂN (CHẠY NỔI) ---
echo "[3/3] Đang khởi động System Control..."
python SystemControl.py

# --- BƯỚC 4: TỰ ĐỘNG DỌN DẸP KHI NHẤN CTRL+C ---
# Khi bạn nhấn Ctrl+C để tắt SystemControl, file sh sẽ tiếp tục chạy xuống đây
echo -e "\nĐang dọn dẹp hệ thống..."
kill $WORKER_PID 2>/dev/null
echo "Đã tắt hoàn toàn hệ thống Smart Home."