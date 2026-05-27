%%writefile SystemControl.py
import json
import time
import psutil # Thêm thư viện này để đo RAM/CPU
import datetime
import os
import joblib
import pandas as pd
import random
import requests
import math
import paho.mqtt.client as mqttclient

# ================= 1. SYSTEM CONFIGURATION =================
PARETO_FILE = "pareto_results.json"
MODEL_FILE  = "hems_solar_model_pro.pkl"

BROKER_ADDRESS = "app.coreiot.io"
PORT = 1883
# ACCESS_TOKEN = "J6YKN35ubnkTlGBF4SbO"
ACCESS_TOKEN = "ZReal11CIeDPWp3xS3hT"

DEVICE_NAMES = [
    # "tasmota-E7DCE7-7399",  # Dev 00
    "Device01",  # Dev 01
    "Device02",  # Dev 02
    "Device03",  # Dev 03
    "Device04",  # Dev 04
    "Device05",   # Dev 05
    "Device06"   # Dev 06
]

CO2_PER_KWH = 0.72
SCHEDULER_PERIOD_SEC = 10
RECOVERY_TIMEOUT_SEC = 30
# ===========================================================
def calculate_evn_cost(total_kwh):
    """Tính tiền điện theo biểu giá 6 bậc của EVN (VNĐ)"""
    cost = 0.0
    kwh = total_kwh

    if kwh > 400:
        cost += (kwh - 400) * 3460
        kwh = 400
    if kwh > 300:
        cost += (kwh - 300) * 3350
        kwh = 300
    if kwh > 200:
        cost += (kwh - 200) * 2998
        kwh = 200
    if kwh > 100:
        cost += (kwh - 100) * 2380
        kwh = 100
    if kwh > 50:
        cost += (kwh - 50) * 2050
        kwh = 50
    if kwh > 0:
        cost += kwh * 1984

    # Tiền điện thực tế thường cộng thêm 8% VAT (bạn có thể nhân 1.08 nếu muốn)
    return cost

# =============== 2. FINITE STATE MACHINE (FSM) ===============
class FSMState:
    OPTIMIZATION = "OPTIMIZATION"
    MANUAL = "MANUAL"
    DEACTIVATE = "DEACTIVATE"
    RECOVERY = "RECOVERY"

class SystemFSM:
    def __init__(self):
        self.state = FSMState.OPTIMIZATION
        self.recovery_start_time = 0

    def trigger(self, event, is_anomaly=False):
        old_state = self.state

        if self.state == FSMState.OPTIMIZATION:
            if event == "sensor_anomaly": self.state = FSMState.DEACTIVATE
            elif event == "user_manual": self.state = FSMState.MANUAL
            elif event == "user_deactivate": self.state = FSMState.DEACTIVATE #new deactivate code

        elif self.state == FSMState.MANUAL:
            if event == "sensor_anomaly": self.state = FSMState.DEACTIVATE
            elif event == "user_auto": self.state = FSMState.OPTIMIZATION
            elif event == "user_deactivate": self.state = FSMState.DEACTIVATE #new deactivate code

        elif self.state == FSMState.DEACTIVATE:
            if event == "user_reset":
                if is_anomaly:
                    print("[FSM] Tu choi Reset. Cam bien van bao loi.")
                else:
                    self.state = FSMState.RECOVERY
                    self.recovery_start_time = time.time()

        elif self.state == FSMState.RECOVERY:
            # if event == "sensor_anomaly":
            if event in ["sensor_anomaly", "user_deactivate"]: #new deactivate code
                print("[FSM] Phat hien su co trong luc cho. Ngat dien.")
                self.state = FSMState.DEACTIVATE
            elif event in ["user_auto", "timeout_auto"]:
                self.state = FSMState.OPTIMIZATION
            elif event == "user_manual":
                self.state = FSMState.MANUAL

        if old_state != self.state:
            print(f"[FSM] Chuyen trang thai: {old_state} -> {self.state}")


# =============== 3. DEVICE MANAGER ===============
class DeviceManager:
    def __init__(self, fsm, lsa_ref=None):
        self.fsm = fsm
        self.lsa_ref = lsa_ref
        self.client = mqttclient.Client(mqttclient.CallbackAPIVersion.VERSION1)
        self.client.username_pw_set(ACCESS_TOKEN)
        self.client.on_connect = self.connected
        self.client.on_message = self.on_message

        try:
            self.client.connect(BROKER_ADDRESS, PORT)
            self.client.loop_start()
        except Exception as e:
            print(f"Loi ket noi MQTT: {e}")

    def connected(self, client, userdata, flags, rc):
        if rc == 0:
            print("Ket noi MQTT thanh cong.")
            client.subscribe('v1/devices/me/attributes')
            client.subscribe('v1/devices/me/rpc/request/+')

            # Gửi trạng thái FSM ngay khi vừa kết nối xong
            # Sử dụng self.fsm (đảm bảo fsm đã được truyền vào lúc khởi tạo mgr)
            initial_payload = {"fsm_state": self.fsm.state}
            client.publish('v1/devices/me/attributes', json.dumps(initial_payload), qos=1)

    def on_message(self, client, userdata, msg):
        # [THÊM VÀO ĐÂY] In ra mọi thứ Python nhận được từ CoreIoT
        print(f"\n[MQTT NHẬN] Topic: {msg.topic}")
        print(f"[MQTT DỮ LIỆU]: {msg.payload.decode('utf-8')}")

        try:
            payload = json.loads(msg.payload.decode('utf-8'))
            current_anomaly = self.lsa_ref.last_anomaly_state if self.lsa_ref else False

            # 1. BẮT LỆNH FSM
            cmd = payload.get('method') or payload.get('mode')
            old_fsm = self.fsm.state # Nhớ trạng thái hiện tại

            if cmd in ['setManual', 'manual']: self.fsm.trigger("user_manual", current_anomaly)
            elif cmd in ['setAuto', 'auto']: self.fsm.trigger("user_auto", current_anomaly)
            elif cmd in ['setReset', 'reset']: self.fsm.trigger("user_reset", current_anomaly)
            elif cmd in ['setDeactivate', 'deactivate']: self.fsm.trigger("user_deactivate", current_anomaly) #new deactivate code

            # Báo cáo trạng thái mới nhất lên CoreIoT để Web thoát cảnh Waiting
            if self.fsm.state != old_fsm:
                self.client.publish('v1/devices/me/attributes', json.dumps({"fsm_state": self.fsm.state}), qos=1)
                print(f"[MQTT BÁO CÁO] Đã đẩy trạng thái mới lên Web: {self.fsm.state}")
            # ==========================================

            # 2. BẮT OBJ
            data_dict = payload.get("shared", payload) # Linh hoạt bắt cả 2 trường hợp

            # Kiểm tra xem gói tin có chứa ít nhất 1 lệnh switch nào không
            opt_keys = ["opt_cost", "opt_co2", "opt_discomfort", "opt_peak", "opt_imb"]
            if any(k in data_dict for k in opt_keys):
                new_toggles = []
                # Map từ key của CoreIoT sang key của file JSON Pareto
                if data_dict.get("opt_cost", False): new_toggles.append("cost")
                if data_dict.get("opt_co2", False): new_toggles.append("co2")
                if data_dict.get("opt_discomfort", False): new_toggles.append("discomfort")
                if data_dict.get("opt_peak", False): new_toggles.append("peakGrid")
                if data_dict.get("opt_imb", False): new_toggles.append("imbalance")

                # Cập nhật vào não của LSA
                if self.lsa_ref:
                    self.lsa_ref.current_user_toggles = new_toggles
                    print(f"[UI] Người dùng vừa đổi chế độ tối ưu: {new_toggles}")

            # 3. BẮT CHỈ SỐ NĂNG LƯỢNG TỪ TASMOTA
            if self.lsa_ref and hasattr(self.lsa_ref, 'dev_state_ref'):
                # Khởi tạo mảng lưu công suất (kW) cho các thiết bị nếu chưa có
                if not hasattr(self.lsa_ref.dev_state_ref, 'power_array'):
                    self.lsa_ref.dev_state_ref.power_array = [0.0] * len(DEVICE_NAMES)

                for d, dev_name in enumerate(DEVICE_NAMES):
                    power_key = f"{dev_name}_ENERGY-Power"
                    total_key = f"{dev_name}_ENERGY-Total"

                    # Cập nhật và lưu trữ chỉ số Công tơ điện cộng dồn (Total)
                    if total_key in payload:
                        total_val = float(payload[total_key])
                        self.lsa_ref.dev_state_ref.current_energy[d] = total_val

                        # Truyền số Total vào Bộ đệm của Logger
                        if hasattr(self, 'hourly_logger'):
                            self.hourly_logger.update_total(d, total_val)

                    # Xác định xem thiết bị có thực sự đang chạy không (>1W)
                    # Bắt công suất tức thời (Power - W)
                    if power_key in payload:
                        power_W = float(payload[power_key])

                        # 1. Cập nhật trạng thái ON/OFF cho FSM
                        self.lsa_ref.dev_state_ref.actual_state[d] = 1 if power_W > 1.0 else 0

                        # 2. Cập nhật công suất (kW) vào mảng
                        self.lsa_ref.dev_state_ref.power_array[d] = power_W / 1000.0

                self.lsa_ref.dev_state_ref.total_current_power = sum(self.lsa_ref.dev_state_ref.power_array)

        except Exception as e:
            # [THÊM VÀO ĐÂY] In ra lỗi thay vì 'pass'
            print(f"[LỖI XỬ LÝ ON_MESSAGE]: {e}")
            # pass

    def send_cmd_to_virtual_hub(self, target_device, power_state):
        power_str = "ON" if power_state == 1 else "OFF"
        payload = {
            "target_device": target_device,
            "shared_power": power_str,
            f"{target_device}_power": power_str
        }
        try:
            start_pub = time.time()
            msg_info = self.client.publish('v1/devices/me/telemetry', json.dumps(payload), qos=1)
            msg_info.wait_for_publish()
            # thêm code time ở đây
            pub_time = (time.time() - start_pub) * 1000
            print(f"-> [MQTT] Thời gian Publish lệnh {power_str} xuống {target_device}: {pub_time:.1f} ms")
        except: pass

    def send_environment_telemetry(self, temp, hum, rad):
        """Gửi Telemetry Nhiệt độ, Độ ẩm, Bức xạ lên CoreIoT"""
        payload = {
            "temperature": round(temp, 2),
            "humidity": round(hum, 2),
            "solar_radiation": round(rad, 2)
        }
        try:
            self.client.publish('v1/devices/me/telemetry', json.dumps(payload), qos=1)
        except: pass

    def send_monthly_attributes(self, cost, co2):
        """Gửi Tổng tiền và CO2 dưới dạng Attributes"""
        payload = {
            "monthly_cost": round(cost, 0), # Tiền tệ làm tròn số chẵn
            "monthly_co2": round(co2, 2)
        }
        try:
            self.client.publish('v1/devices/me/attributes', json.dumps(payload), qos=1)
        except: pass

    def send_daily_schedule(self, schedule_dict):
        """
        Đóng gói mảng 24h thành JSON và gửi lên CoreIoT
        """
        # Tạo object JSON với key 'daily_schedule' để CoreIoT dễ dàng map vào Widget
        payload_dict = {
            "daily_schedule": schedule_dict
        }

        # Chuyển đổi Dictionary của Python thành chuỗi JSON chuẩn
        payload_json = json.dumps(payload_dict)

        # Push lên topic
        self.client.publish('v1/devices/me/attributes', payload_json)

class BatteryManager:
    def __init__(self, capacity=5.0, max_power=2.5, initial_soc=0.3):
        # Thông số phần cứng của Pin
        self.capacity = capacity        # Tổng dung lượng (kWh)
        self.max_power = max_power      # Công suất sạc/xả tối đa (kW)
        self.efficiency = 0.95          # Hiệu suất sạc/xả (95%)

        # Giới hạn an toàn để chống chai Pin
        self.min_energy = capacity * 0.20 # Không xả cạn dưới 20%
        self.max_energy = capacity * 0.95 # Không sạc đầy quá 95%

        # Trạng thái hiện tại
        self.current_energy = capacity * initial_soc

    def simulate_grid_impact(self, net_load, duration_hours):
        """
        Dự tính lượng điện Lưới cần mua/bán nếu gánh 'net_load' trong 'duration_hours'.
        Hàm này KHÔNG làm thay đổi mức pin thật.
        net_load > 0: Thiếu điện (Cần xả pin)
        net_load < 0: Dư điện (Cần sạc pin)
        """
        energy_req = net_load * duration_hours # Chuyển kW sang kWh
        simulated_energy = self.current_energy
        grid_energy = 0.0

        if energy_req < 0:
            # --- DƯ ĐIỆN -> SẠC ---
            excess_energy = abs(energy_req)
            space_left = self.max_energy - simulated_energy
            max_can_charge_by_power = (self.max_power * duration_hours) * self.efficiency

            # Lượng nạp thực tế bị giới hạn bởi: chỗ trống, công suất sạc, và điện dư
            actual_charge = min(excess_energy * self.efficiency, space_left, max_can_charge_by_power)

            # Điện dư không sạc hết sẽ đẩy lên lưới (mang dấu âm)
            grid_energy = -(excess_energy - (actual_charge / self.efficiency))

        elif energy_req > 0:
            # --- THIẾU ĐIỆN -> XẢ ---
            deficit_energy = energy_req
            energy_available = simulated_energy - self.min_energy
            max_can_discharge_by_power = (self.max_power * duration_hours) / self.efficiency

            # Lượng xả thực tế bị giới hạn bởi: pin còn lại, công suất xả, và điện thiếu
            actual_discharge = min(deficit_energy / self.efficiency, energy_available, max_can_discharge_by_power)

            # Phần tải pin gánh không nổi phải mua từ lưới (mang dấu dương)
            grid_energy = deficit_energy - (actual_discharge * self.efficiency)

        return grid_energy # >0 là mua lưới, <0 là đẩy lưới, =0 là pin gánh hết

    def commit_action(self, net_load, duration_hours):
        """
        Thực thi sạc/xả thật sự vào biến current_energy
        """
        energy_req = net_load * duration_hours

        if energy_req < 0: # Sạc
            excess_energy = abs(energy_req)
            space_left = self.max_energy - self.current_energy
            max_can_charge_by_power = (self.max_power * duration_hours) * self.efficiency
            actual_charge = min(excess_energy * self.efficiency, space_left, max_can_charge_by_power)
            self.current_energy += actual_charge

        elif energy_req > 0: # Xả
            deficit_energy = energy_req
            energy_available = self.current_energy - self.min_energy
            max_can_discharge_by_power = (self.max_power * duration_hours) / self.efficiency
            actual_discharge = min(deficit_energy / self.efficiency, energy_available, max_can_discharge_by_power)
            self.current_energy -= actual_discharge

    def get_soc_percent(self):
        return (self.current_energy / self.capacity) * 100

    def get_available_discharge(self, duration_hours=1.0):
        """
        Tính toán lượng điện năng (kWh) TỐI ĐA mà pin có thể cung cấp ra cho Tải
        trong khoảng thời gian duration_hours, có xét đến hiệu suất Inverter.
        """
        # 1. Năng lượng HÓA HỌC thực tế bên trong pin có thể rút ra (đã chừa lại 20%)
        internal_energy_available = max(0.0, self.current_energy - self.min_energy)

        # 2. Năng lượng ĐIỆN tối đa bơm ra tải (sau khi bị suy hao qua Inverter 95%)
        max_energy_to_house = internal_energy_available * self.efficiency

        # 3. Giới hạn vật lý công suất xả của Inverter (VD: 2.5kW * 1h = 2.5kWh)
        max_inverter_output = self.max_power * duration_hours

        # Khả năng cấp điện thật sự sẽ bị giới hạn bởi cái nào nhỏ hơn
        return min(max_energy_to_house, max_inverter_output)

# =============== 4. DEVICE STATE & PREDICTOR ===============
class DeviceState:
    def __init__(self, n):
        self.n = n
        self.completed_runs = [0] * n        # Đếm số lần thực tế đã chạy
        self.last_state = [0] * n
        self.actual_state = [0] * n          # Trạng thái thực tế (đang có điện hay không)
        self.current_energy = [0.0] * n      # Số kWh hiện tại lấy từ Tasmota
        self.energy_start_of_hour = [0.0] * n # Chỉ số kWh chốt ở đầu mỗi khung giờ
        self.last_update_hour = -1
        self.interrupted_this_hour = [False] * n

        self.monthly_kwh = 0.0   # Tổng điện năng (kWh) xài trong tháng
        self.monthly_cost = 0.0
        self.monthly_co2 = 0.0
        self.current_month = (datetime.datetime.now() + datetime.timedelta(hours=7)).month

    def reset_daily(self):
        print("--- RESET CHỈ TIÊU NGÀY MỚI ---")
        self.completed_runs = [0] * self.n
        self.last_state = [0] * self.n
        self.energy_start_of_hour = self.current_energy[:]
        self.last_update_hour = -1
        self.interrupted_this_hour = [False] * self.n

class SolarPredictor:
    def __init__(self, path):
        self.model = None
        if os.path.exists(path):
            try: self.model = joblib.load(path)
            except: pass

    def predict(self, temp, hum, rad, hour):
        if not self.model:
            return 0.0
        df = pd.DataFrame({ "feat_hour": [hour], "feat_month": [datetime.datetime.now().month], "humidity_pct": [hum], "outdoor_temp_C": [temp], "solar_irradiance_Wm2": [rad] })
        if hasattr(self.model, "feature_names_in_"):
            try: df = df[self.model.feature_names_in_]
            except: pass
        return max(0.0, self.model.predict(df)[0])

class HourlyEnergyLogger:
    def __init__(self, filename="data/consumption.csv"):
        self.filename = filename
        # Chốt mốc giờ hiện tại (VD: 14:25 -> 14:00:00)
        self.current_hour = datetime.datetime.now().replace(minute=0, second=0, microsecond=0)

        # Mảng lưu trữ chỉ số Total (kWh)
        self.start_total = [None] * 6
        self.latest_total = [None] * 6

        # Ánh xạ tên thiết bị theo đúng chuẩn file CSV của bạn
        self.device_labels = [
            "Smart Plug 01", "Smart Plug 02", "Smart Plug 03",
            "Smart Plug 04", "Smart Plug 05", "Smart Plug TEST"
        ]

        # Khởi tạo file với Header nếu file chưa tồn tại
        if not os.path.exists(self.filename):
            header = "Timestamp;Entity Name;" + ";".join(self.device_labels) + "\n"
            with open(self.filename, 'w', encoding='utf-8') as f:
                f.write(header)

    def update_total(self, dev_index, total_val):
        """Cập nhật chỉ số Total liên tục từ Tasmota"""
        self.latest_total[dev_index] = total_val
        # Nếu vừa khởi động Server, lấy chỉ số đầu tiên làm mốc đầu giờ
        if self.start_total[dev_index] is None:
            self.start_total[dev_index] = total_val

    def check_and_log_hourly(self):
        """Hàm này sẽ được gọi mỗi 10 giây để canh giờ"""
        now = datetime.datetime.now()
        now_hour = now.replace(minute=0, second=0, microsecond=0)

        # Nếu đã bước sang giờ mới (VD: 15:00 > 14:00)
        if now_hour > self.current_hour:
            self._write_log(self.current_hour) # Ghi log cho giờ VỪA QUA

            # Reset lại mốc thời gian và mốc Total cho giờ tiếp theo
            self.current_hour = now_hour
            for i in range(6):
                if self.latest_total[i] is not None:
                    self.start_total[i] = self.latest_total[i]

    def _write_log(self, log_hour):
        timestamp_str = log_hour.strftime("%Y-%m-%d %H:00:00")
        active_entities = []
        consumptions = []

        for i in range(6):
            if self.start_total[i] is not None and self.latest_total[i] is not None:
                # Năng lượng tiêu thụ trong 1 giờ = Total cuối giờ - Total đầu giờ
                consumed = self.latest_total[i] - self.start_total[i]
                if consumed < 0: consumed = 0.0 # Bỏ qua nếu Tasmota bị reset công tơ
            else:
                consumed = 0.0

            # Nếu có xài điện (>0.001 kWh) thì đưa vào danh sách
            if consumed > 0.001:
                active_entities.append(self.device_labels[i])
                consumptions.append(str(consumed))
            else:
                consumptions.append("") # Không xài thì để rỗng -> ra dấu ;;

        entity_name_str = " ".join(active_entities)

        # Nếu không có thiết bị nào chạy thì để trống
        if not active_entities:
            entity_name_str = ""

        # Ráp thành 1 dòng String phân cách bằng dấu ;
        row_data = [timestamp_str, entity_name_str] + consumptions
        row_str = ";".join(row_data) + "\n"

        try:
            with open(self.filename, 'a', encoding='utf-8') as f:
                f.write(row_str)
            print(f"[LOG] Đã đóng gói và ghi dữ liệu tiêu thụ cho giờ: {timestamp_str}")
        except Exception as e:
            print(f"[LỖI GHI CSV] {e}")

# =============== 5. LSA CORE ===============
class LazySchedulingAgent:
    def __init__(self, pareto, solar_predictor, device_mgr, fsm):
        self.pareto = pareto
        self.solar = solar_predictor
        self.mgr = device_mgr
        self.fsm = fsm
        self.last_anomaly_state = False
        self.battery = BatteryManager(capacity=5.0, max_power=2.5, initial_soc=0.5)
        self.current_user_toggles = []

    def sort_plans_by_user_prefs(self, pareto_data, active_buttons):
        # 5 tiêu chí gốc trong file Pareto của bạn
        ALL_OBJS = ["cost", "co2", "discomfort", "peakGrid", "imbalance"]
        if not active_buttons:
            active_buttons = ALL_OBJS

        # Những tiêu chí người dùng không chọn sẽ dùng làm Tie-breaker
        inactive_buttons = [k for k in ALL_OBJS if k not in active_buttons]

        # Bước 1: Chuẩn hóa Min-Max để đưa mọi đơn vị (VNĐ, kg, %) về 0.0 - 1.0
        mins = {k: float('inf') for k in ALL_OBJS}
        maxs = {k: float('-inf') for k in ALL_OBJS}
        for p in pareto_data:
            for k in ALL_OBJS:
                mins[k] = min(mins[k], p["objectives"][k])
                maxs[k] = max(maxs[k], p["objectives"][k])

        scored_plans = []
        for p in pareto_data:
            # Tính Điểm Chính (Primary) cho các nút người dùng bấm
            p_dist_sq = 0.0
            for k in active_buttons:
                den = maxs[k] - mins[k] if maxs[k] - mins[k] > 1e-9 else 1.0
                p_dist_sq += ((p["objectives"][k] - mins[k]) / den) ** 2
            primary_score = math.sqrt(p_dist_sq)

            # Tính Điểm Phụ (Secondary) cho các nút còn lại
            s_dist_sq = 0.0
            for k in inactive_buttons:
                den = maxs[k] - mins[k] if maxs[k] - mins[k] > 1e-9 else 1.0
                s_dist_sq += ((p["objectives"][k] - mins[k]) / den) ** 2
            secondary_score = math.sqrt(s_dist_sq)

            scored_plans.append((primary_score, secondary_score, p))

        # Sắp xếp ưu tiên: Điểm chính trước (làm tròn 4 số), sau đó đến điểm phụ
        scored_plans.sort(key=lambda x: (round(x[0], 4), x[1]))
        return [p for _, _, p in scored_plans]
    # def get_sensors(self):
    #     temp = random.uniform(25, 65)
    #     hum = random.uniform(60, 99)
    #     rad = random.uniform(0, 800) if 6 <= datetime.datetime.now().hour <= 17 else 0
    #     power = random.uniform(1.0, 6.0)

    #     is_anomaly = (temp > 60) or (hum > 95) or (power > 5.5)
    #     self.last_anomaly_state = is_anomaly

    #     return {
    #         "temp": temp, "hum": hum, "rad": rad,
    #         "power": power, "is_anomaly": is_anomaly
    #     }

    def get_sensors(self):
        """
        Lấy dữ liệu môi trường: Ưu tiên kịch bản sự cố -> API giả lập (Flask) -> API thật (Open-Meteo).
        """
        power = getattr(self.dev_state_ref, 'total_current_power', 1.5)
        now_hour = (datetime.datetime.utcnow().hour + 7) % 24

        # =================================================================
        # 1. KIỂM TRA SỰ CỐ: THIẾU HỤT NĂNG LƯỢNG (Kịch bản Bão - Giờ 12)
        # =================================================================
        if os.path.exists("trigger_cloudy.txt"):
            print("\n[CẢNH BÁO MÔI TRƯỜNG] Bức xạ mặt trời bằng 0!")
            print("[HỆ THỐNG] Nguy cơ thiếu hụt năng lượng. Kích hoạt phân tích hệ thống dự phòng...")
            if self.battery.get_soc_percent() > 30.0:
                self.battery.current_energy = self.battery.capacity * 0.25

            self.last_anomaly_state = False
            return {"temp": 24.0, "hum": 98.0, "rad": 0.0, "power": power, "is_anomaly": False}

        # =================================================================
        # 2. KIỂM TRA SỰ CỐ: KHẨN CẤP (Deactivate)
        # =================================================================
        if os.path.exists("trigger_deactivate.txt"):
            print("\n[BÁO ĐỘNG ĐỎ] Phát hiện thông số cảm biến vượt ngưỡng an toàn!")
            print(f"[HỆ THỐNG] Chuẩn bị kích hoạt ngắt điện khẩn cấp (DEACTIVATE)...")

            self.last_anomaly_state = True
            return {"temp": 55.0, "hum": 45.0, "rad": 700.0, "power": 6.5, "is_anomaly": True}

        # =================================================================
        # 3. CHẾ ĐỘ GIẢ LẬP API (Gọi xuống Flask Server Localhost)
        # =================================================================
        if os.path.exists("trigger_sim.txt"):
            url = f"http://localhost:5000/v1/forecast/{now_hour}"
            try:
                response = requests.get(url, timeout=3)
                response.raise_for_status()
                data = response.json()

                current_weather = data.get("current", {})

                temp = current_weather.get("outdoor_temp_C", 30.0)
                hum = current_weather.get("humidity_pct", 70.0)
                rad = current_weather.get("solar_irradiance_Wm2", 0.0)

                print(f"[MOCK API - {now_hour} Giờ] Nhiệt độ: {temp}°C, Ẩm: {hum}%, Bức xạ PV: {rad} W/m²")

            except Exception as e:
                print(f"[LỖI MOCK API] Không thể kết nối Flask Server ({e}). Đang dùng số mặc định.")
                temp, hum, rad = 30.0, 70.0, 0.0

            is_anomaly = (temp > 45) or (power > 5.5)
            self.last_anomaly_state = is_anomaly
            return {"temp": temp, "hum": hum, "rad": max(0.0, rad), "power": power, "is_anomaly": is_anomaly}

        # =================================================================
        # 4. CHẾ ĐỘ BÌNH THƯỜNG: LẤY DỮ LIỆU THỰC TẾ (API Open-Meteo)
        # =================================================================
        """
        Lấy dữ liệu thời tiết thực tế của TP.HCM (Sài Gòn) từ API Open-Meteo.
        Không cần API Key. Có fallback (dự phòng) nếu mất mạng.
        """
        # Tọa độ trung tâm TP.HCM
        LAT = 10.8231
        LON = 106.6297
        # Tọa độ ở neu nũ nết ở nĩ
        # LAT = 36.46
        # LON = 116.87

        # Endpoint API lấy thời tiết ngay lúc này (current)
        url = f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}&current=temperature_2m,relative_humidity_2m,shortwave_radiation&timezone=Asia%2FBangkok"

        try:
            # Gọi API với timeout 5 giây để tránh treo hệ thống
            response = requests.get(url, timeout=5)
            response.raise_for_status() # Bắt lỗi nếu mã HTTP không phải 200
            data = response.json()

            current_weather = data.get("current", {})

            # Trích xuất dữ liệu
            temp = current_weather.get("temperature_2m", 30.0)
            hum = current_weather.get("relative_humidity_2m", 70.0)
            rad = current_weather.get("shortwave_radiation", 0.0)

            print(f"[API Thời tiết] Sài Gòn: {temp}°C, Ẩm {hum}%, Bức xạ {rad} W/m²")

        except Exception as e:
            # FALLBACK: Nếu rớt mạng hoặc API lỗi, dùng giá trị mặc định theo giờ
            now_hour = datetime.datetime.now().hour
            print(f"[CẢNH BÁO] Lỗi API thời tiết ({e}). Chuyển sang dữ liệu mô phỏng dự phòng.")
            temp = 32.0
            hum = 70.0
            # Tự tạo bức xạ giả lập: trưa nắng gắt, sáng/chiều nắng yếu, tối tắt nắng
            if 7 <= now_hour <= 17:
                # Mô phỏng đường cong hình chuông (đỉnh lúc 12h trưa)
                rad = 800.0 * (1 - abs(now_hour - 12) / 6.0)
            else:
                rad = 0.0

        # Lấy thông số tổng tải thực tế đang chạy (Power)
        # Giả định bạn có biến total_current_power, nếu không thì để mặc định
        power = getattr(self.dev_state_ref, 'total_current_power', 1.5)

        # Đánh giá cảnh báo bất thường (Anomaly)
        # Nhiệt độ > 45C (báo cháy/quá nhiệt) hoặc tải vượt mức an toàn 5.5kW
        is_anomaly = (temp > 45) or (power > 5.5)
        self.last_anomaly_state = is_anomaly

        return {
            "temp": temp,
            "hum": hum,
            "rad": max(0.0, rad), # Đảm bảo bức xạ không bao giờ âm
            "power": power,
            "is_anomaly": is_anomaly
        }

    def get_plan_demand(self, plan, weekday, hour):
        alloc_h = plan["allocation"][weekday][hour]

        # Cộng tất cả các nguồn trừ Grid
        local_demand = sum(value for key, value in alloc_h.items() if key != "Grid")
        return local_demand

    def step(self, dev_state):
        now = datetime.datetime.now() + datetime.timedelta(hours=7)
        wd, h = now.weekday(), now.hour

        # [CODE THÊM VÀO] Đo tài nguyên hệ thống mỗi khi vào chu kỳ
        process = psutil.Process(os.getpid())
        ram_usage = process.memory_info().rss / (1024 * 1024)  # Đổi sang MB
        cpu_usage = psutil.cpu_percent(interval=None)
        print(f"\n[HIỆU NĂNG] CPU: {cpu_usage}% | RAM: {ram_usage:.2f} MB")

        # 1. Kiểm tra các thông số cost co2 và reset khi sang tháng mới
        if now.month != dev_state.current_month:
            print(f"\n--- BẮT ĐẦU THÁNG {now.month}: RESET TIỀN ĐIỆN & CO2 ---")
            dev_state.monthly_kwh = 0.0  # Reset tổng điện
            dev_state.monthly_cost = 0.0
            dev_state.monthly_co2 = 0.0
            dev_state.current_month = now.month
            self.mgr.send_monthly_attributes(0.0, 0.0)

        # Cập nhật năng lượng và quota qua từng khung giờ
        if h != dev_state.last_update_hour:
            if dev_state.last_update_hour != -1:
                print(f"\n--- TỔNG KẾT KHUNG GIỜ {dev_state.last_update_hour} ---")
                hourly_total_kwh = 0.0

                for d in range(dev_state.n):
                    consumed = dev_state.current_energy[d] - dev_state.energy_start_of_hour[d]
                    if consumed < 0: consumed = dev_state.current_energy[d]

                    if consumed > 0.01:
                        hourly_total_kwh += consumed
                        if not dev_state.interrupted_this_hour[d]:
                            dev_state.completed_runs[d] += 1
                            print(f" + {DEVICE_NAMES[d]}: Xài {consumed:.3f}kWh -> Xong {dev_state.completed_runs[d]} lần.")
                        else:
                            print(f" + {DEVICE_NAMES[d]}: BỊ HỦY KẾT QUẢ do cúp điện!")
                    else:
                        print(f" + {DEVICE_NAMES[d]}: 0 kWh")

                # 2. Tính cost, co2 và gửi lên coreiot
                # ========================================================
                # Cộng dồn số điện của giờ này vào tổng số điện của tháng
                dev_state.monthly_kwh += hourly_total_kwh

                # Gọi hàm tính tiền điện bậc thang (Dựa vào tổng số điện từ đầu tháng đến giờ)
                dev_state.monthly_cost = calculate_evn_cost(dev_state.monthly_kwh)

                # CO2 thì vẫn tính tuyến tính bình thường
                dev_state.monthly_co2 += hourly_total_kwh * CO2_PER_KWH

                self.mgr.send_monthly_attributes(dev_state.monthly_cost, dev_state.monthly_co2)

                print(f" -> [THÁNG {now.month}] Tổng điện: {dev_state.monthly_kwh:.2f} kWh")
                print(f" -> [THÁNG {now.month}] Tiền điện (Bậc thang): {dev_state.monthly_cost:,.0f} VNĐ | CO2: {dev_state.monthly_co2:.2f} kg")

            dev_state.energy_start_of_hour = dev_state.current_energy[:]
            dev_state.interrupted_this_hour = [False] * dev_state.n
            dev_state.last_update_hour = h

        if h == 0 and sum(dev_state.completed_runs) > 0:
            dev_state.reset_daily()

        if now.minute == 0 and now.second < 10:
            print(f"[{now.strftime('%H:%M:%S')}] Né đỉnh tải API đầu giờ. Tạm dừng 5 giây...")
            time.sleep(5)

        # Thêm biến time
        start_api = time.time()
        s = self.get_sensors()
        api_time = (time.time() - start_api) * 1000  # Tính bằng mili-giây (ms)
        self.mgr.send_environment_telemetry(s['temp'], s['hum'], s['rad'])
        target_states = dev_state.last_state[:]

        print(f"\n[{now.strftime('%H:%M:%S')}] Tai: {s['power']:.2f}kW | Temp: {s['temp']:.1f}C")

        if s['is_anomaly']:
            old_fsm = self.fsm.state
            self.fsm.trigger("sensor_anomaly", is_anomaly=True)
            # Gửi DEACTIVATE lên Server để Web đỏ màn hình
            if self.fsm.state == FSMState.DEACTIVATE and old_fsm != FSMState.DEACTIVATE:
                self.mgr.client.publish('v1/devices/me/attributes', json.dumps({"fsm_state": self.fsm.state}), qos=1)
            # Nếu FSM nhảy sang DEACTIVATE, kiểm tra xem máy nào ĐANG CHẠY thì cắm cờ máy đó
            if self.fsm.state == FSMState.DEACTIVATE:
                for d in range(dev_state.n):
                    if dev_state.last_state[d] == 1:
                        dev_state.interrupted_this_hour[d] = True

        if self.fsm.state == FSMState.OPTIMIZATION:
            # 0. Khởi tạo "Két sắt" khóa kịch bản (chỉ chạy ở lần vòng lặp đầu tiên)
            if not hasattr(self, 'locked_hour'):
                self.locked_hour = -1
                self.current_locked_plan = None

            # 1. Liên tục đọc thời tiết và Pin mỗi 10s để cảnh giới
            start_rf = time.time() # thêm để tính time
            solar_now = self.solar.predict(s["temp"], s["hum"], s["rad"], h)
            rf_time = (time.time() - start_rf) * 1000 # Tính bằng ms

            soc = self.battery.get_soc_percent()
            print(f"-> Dự báo PV: {solar_now:.2f} kW | Pin hiện tại: {soc:.1f}%")
            # [CODE THÊM VÀO] In kết quả thời gian đáp ứng
            print(f"-> [LATENCY] API Thời tiết: {api_time:.1f} ms | AI Predict: {rf_time:.1f} ms")

            # 2. XÁC ĐỊNH TÌNH TRẠNG KHẨN CẤP (Real-time Override)
            # Ngưỡng khẩn cấp: Pin dưới 20% VÀ năng lượng mặt trời < 0.5kW
            emergency_trigger = False
            if soc < 20.0 and solar_now < 0.5:
                emergency_trigger = True

            # BỘ NÃO CHIẾN LƯỢC (Chỉ chạy khi đổi giờ HOẶC khẩn cấp)
            if h != self.locked_hour or emergency_trigger:
                if emergency_trigger:
                    print("\n[CẢNH BÁO] THỜI TIẾT XẤU + PIN CẠN! KÍCH HOẠT ĐỔI KỊCH BẢN KHẨN CẤP!")
                else:
                    print(f"\n--- [HOUR-AHEAD] CHỐT LỊCH CHO KHUNG GIỜ {h}:00 ---")

                # Lấy danh sách nút bấm từ người dùng (dùng bản sao an toàn)
                user_toggles = getattr(self, 'current_user_toggles', [])[:]

                # Chế độ Auto-Pilot (kích hoạt khi người dùng không bấm gì)
                if not user_toggles:
                    if soc <= 30.0 and solar_now < 0.5:
                        user_toggles = ["cost", "peakGrid"]
                        print(f"[AUTO-PILOT] Sinh Ton! Pin {soc:.1f}%. Ép tối ưu Cost & PeakGrid.")
                    elif soc >= 80.0 and solar_now >= 1.5:
                        user_toggles = ["discomfort"]
                        print(f"[AUTO-PILOT] Tận Hưởng! Pin {soc:.1f}%. Ép tối đa tiện nghi.")
                    elif soc <= 50.0 and solar_now >= 1.5:
                        user_toggles = ["co2", "cost"]
                        print(f"[AUTO-PILOT] Tích Lũy! Pin {soc:.1f}%. Hạn chế tải để sạc Pin.")
                    else:
                        print(f"[AUTO-PILOT] Bình thường. Chọn kịch bản Knee Point cân bằng.")

                start_lsa = time.time() # Bắt đầu bấm giờ thuật toán LSA

                # Xếp hạng 100 kịch bản theo lệnh (User hoặc Auto-Pilot)
                ranked_plans = self.sort_plans_by_user_prefs(self.pareto, user_toggles)

                # 3. LỌC TIẾN TRÌNH: Tôn trọng các thiết bị đang chạy dở dang
                valid_plans = []
                for p in ranked_plans:
                    is_valid = True
                    for d in range(dev_state.n):
                        # Đếm tổng định mức ngày (Target)
                        target_runs = sum(p["schedule"][wd][d])

                        # Đếm số giờ tương lai (Future)
                        future_runs = sum(p["schedule"][wd][d][h:])

                        # ĐIỀU KIỆN ĐỘC TÔN: KHỚP LƯỢNG QUOTA CHÍNH XÁC
                        # Tổng thực tế đã chạy + Tương lai == Phải bằng đúng Quota
                        if dev_state.completed_runs[d] + future_runs != target_runs:
                            is_valid = False
                            break

                    if is_valid:
                        valid_plans.append(p)

                # Cứu cánh cực đoan
                if not valid_plans:
                    valid_plans = ranked_plans
                    print("[CẢNH BÁO KHẨN] Buộc phải phá vỡ định mức để bảo vệ hệ thống!")

                best_plan = None
                duration_hr = 1.0

                for p in valid_plans:
                    # Trỏ chính xác vào Object phân bổ năng lượng của khung giờ h trong ngày wd
                    expected_local_energy = self.get_plan_demand(p, wd, h)

                    # Tính năng lượng nội bộ THỰC TẾ có thể cung cấp
                    available_battery = self.battery.get_available_discharge(duration_hr)
                    real_local_energy = solar_now + available_battery

                    # ĐIỀU KIỆN CHỐT HẠ: Thực tế >= Yêu cầu của Pareto
                    if real_local_energy >= expected_local_energy:
                        best_plan = p

                        # Tính Net Load để trừ Pin vật lý (Tải tổng - Solar thực tế)
                        demand = self.get_plan_demand(p, wd, h)
                        best_net_load = demand - solar_now
                        break

                # Cứu cánh: Thời tiết thực tế quá xấu so với Pareto
                if best_plan is None:
                    best_plan = valid_plans[0]
                    best_net_load = self.get_plan_demand(best_plan, wd, h) - solar_now
                    print(f"[CẢNH BÁO] Thực tế thiếu hụt Solar so với Pareto. Buộc chạy Plan Top 1 và bù bằng điện lưới!")

                # Tính Tải thực (chỉ để truyền số liệu lưu log và trừ Pin)
                best_net_load = self.get_plan_demand(best_plan, wd, h) - solar_now
                grid_impact = self.battery.simulate_grid_impact(best_net_load, duration_hr)

                if best_plan:
                    # Trừ Pin thật và cất kịch bản vào Két sắt
                    self.battery.commit_action(best_net_load, duration_hr)
                    self.current_locked_plan = best_plan
                    self.locked_hour = h
                    # [CODE THÊM VÀO] Chốt thời gian chạy xong LSA
                    lsa_time = (time.time() - start_lsa) * 1000
                    print(f"-> [LATENCY] Thuật toán LSA lọc 100 kịch bản: {lsa_time:.1f} ms")
                    # ======
                    print(f"-> ĐÃ CHỐT Plan {best_plan['id']} (User: {user_toggles}) | Grid: {grid_impact*1000:.1f} Wh | Pin: {self.battery.get_soc_percent():.1f}%")
                    try:
                        display_schedule = {}
                        # Duyệt qua các thiết bị để lấy mảng 24 giờ của ngày hôm nay (wd)
                        for d in range(dev_state.n):
                            dev_name = DEVICE_NAMES[d]
                            # best_plan["schedule"][wd][d] là một mảng gồm 24 số [0, 1, 0, 1...]
                            display_schedule[dev_name] = best_plan["schedule"][wd][d]

                        # Gọi hàm từ MQTT Manager để đẩy JSON lên Server
                        self.mgr.send_daily_schedule(display_schedule)
                        print("-> Đã đồng bộ lịch trình 24h mới nhất lên CoreIoT Dashboard!")
                    except Exception as e:
                        print(f"[LỖI] Không thể gửi lịch trình lên CoreIoT: {e}")

            # THỰC THI PHẢN XẠ (Vẫn chạy mỗi 10 giây)
            if self.current_locked_plan:
                final_states = []
                for d in range(dev_state.n):
                    target_runs_per_day = sum(self.current_locked_plan["schedule"][wd][d])
                    raw_cmd = self.current_locked_plan["schedule"][wd][d][h]

                    # Quản lý Quota: Nếu đã chạy đủ số lần trong ngày thì ép tắt
                    if raw_cmd == 1 and dev_state.completed_runs[d] >= target_runs_per_day:
                        final_states.append(0)
                    else:
                        final_states.append(raw_cmd)

                target_states = final_states

        elif self.fsm.state == FSMState.MANUAL:
            print("-> Che do Manual. Cac thiet bi hoat dong tu do (He thong van dang theo doi dien nang).")
            target_states = getattr(dev_state, 'actual_state', dev_state.last_state)[:]

        elif self.fsm.state == FSMState.DEACTIVATE:
            target_states = [0] * dev_state.n

        elif self.fsm.state == FSMState.RECOVERY:
            time_left = RECOVERY_TIMEOUT_SEC - (time.time() - self.fsm.recovery_start_time)
            print(f"-> RECOVERY: Cho xac nhan... ({int(time_left)}s)")

        print(f"--- TRẠNG THÁI HỆ THỐNG: [{self.fsm.state}] ---")

        for d, state in enumerate(target_states):
            if d < len(DEVICE_NAMES):
                target_device = DEVICE_NAMES[d]
                status_str = "ON" if state else "OFF"

                if self.fsm.state in [FSMState.OPTIMIZATION, FSMState.DEACTIVATE] and target_states[d] != dev_state.last_state[d]:
                    self.mgr.send_cmd_to_virtual_hub(target_device, state)
                    time.sleep(0.1)

                print(f"   + {target_device:<10}: {status_str} | Đã xong: {dev_state.completed_runs[d]} lần")

        dev_state.last_state = target_states[:]
        print("-" * 40)

        return target_states, h


# ================= 6. MAIN LOOP =================
def load_pareto_data(path):
    if not os.path.exists(path):
        print(f"[LOI] Khong tim thay file '{path}'. Vui long upload lai file.")
        return [], 0
    with open(path) as f: data = json.load(f)
    return data["pareto"], len(data["pareto"][0]["schedule"][0])

def main():
    print("Khoi dong he thong Smart Home FSM...")
    if not os.path.exists(PARETO_FILE) or not os.path.exists(MODEL_FILE):
        print("\n[HỆ THỐNG] Lần đầu khởi động. Đang kiểm tra dữ liệu từ BackgroundWorker...")

        while True:
            pareto_ready = os.path.exists(PARETO_FILE)
            model_ready = os.path.exists(MODEL_FILE)

            if pareto_ready and model_ready:
                print("[HỆ THỐNG] Cả Pareto JSON và Model RF đều đã sẵn sàng!")
                break # Phá vỡ vòng lặp, đi tiếp xuống dưới

            # Báo cáo file nào còn thiếu
            missing = []
            if not pareto_ready: missing.append("Pareto JSON")
            if not model_ready: missing.append("Model RF")

            print(f"Vui lòng chờ, đang đợi Worker tạo: {', '.join(missing)}...")
            time.sleep(2) # Ngủ 2 giây rồi nhìn ra ổ cứng check lại
    pareto, num_dev = load_pareto_data(PARETO_FILE)
    if num_dev == 0:
        print("He thong dung hoat dong do thieu du lieu.")
        return

    if not os.path.exists(MODEL_FILE):
        print(f"[CANH BAO] Khong tim thay model '{MODEL_FILE}'. Dung cong thuc mac dinh.")

    fsm = SystemFSM()
    dev_mgr = DeviceManager(fsm)
    solar_model = SolarPredictor(MODEL_FILE)
    dev_state = DeviceState(num_dev)
    hourly_logger = HourlyEnergyLogger("data/consumption.csv")
    dev_mgr.hourly_logger = hourly_logger

    lsa = LazySchedulingAgent(pareto, solar_model, dev_mgr, fsm)

    dev_mgr.lsa_ref = lsa
    lsa.dev_state_ref = dev_state
    last_ai_run = 0

    # --- LƯU LẠI THỜI GIAN CẬP NHẬT FILE CUỐI CÙNG ---
    last_pareto_mtime = os.path.getmtime(PARETO_FILE) if os.path.exists(PARETO_FILE) else 0
    last_model_mtime = os.path.getmtime(MODEL_FILE) if os.path.exists(MODEL_FILE) else 0
    last_check_file_time = 0

    try:
        while True:
            current_time = time.time()

            hourly_logger.check_and_log_hourly()

            # 1. HOT RELOAD: Kiểm tra file cập nhật định kỳ mỗi 60 giây
            if current_time - last_check_file_time >= 60:
                last_check_file_time = current_time

                # Kiểm tra file Pareto
                if os.path.exists(PARETO_FILE):
                    current_pareto_mtime = os.path.getmtime(PARETO_FILE)
                    if current_pareto_mtime > last_pareto_mtime:
                        print("\n[HỆ THỐNG] Phát hiện file Pareto mới. Đang nạp lại (Hot Reload)...")
                        try:
                            new_pareto, _ = load_pareto_data(PARETO_FILE)
                            lsa.pareto = new_pareto
                            last_pareto_mtime = current_pareto_mtime
                            print("[HỆ THỐNG] Nạp Pareto thành công!")
                        except Exception as e:
                            print(f"[CẢNH BÁO] Nạp Pareto thất bại: {e}. Giữ nguyên dữ liệu cũ.")

                # Kiểm tra file Model RF
                if os.path.exists(MODEL_FILE):
                    current_model_mtime = os.path.getmtime(MODEL_FILE)
                    if current_model_mtime > last_model_mtime:
                        print("\n[HỆ THỐNG] Phát hiện Model Dự báo mới. Đang nạp lại (Hot Reload)...")
                        try:
                            lsa.solar = SolarPredictor(MODEL_FILE)
                            last_model_mtime = current_model_mtime
                            print("[HỆ THỐNG] Nạp Model thành công!")
                        except Exception as e:
                            print(f"[CẢNH BÁO] Nạp Model thất bại: {e}. Giữ nguyên model cũ.")

            # 2. Xử lý FSM Recovery
            if fsm.state == FSMState.RECOVERY:
                if current_time - fsm.recovery_start_time >= RECOVERY_TIMEOUT_SEC:
                    print("\n[TIMEOUT] Het thoi gian cho. Chuyen ve Auto.")
                    fsm.trigger("timeout_auto", is_anomaly=lsa.last_anomaly_state)

                    # Báo cho Server biết Python đã tự động nhảy về OPTIMIZATION
                    dev_mgr.client.publish('v1/devices/me/attributes', json.dumps({"fsm_state": fsm.state}), qos=1)

            if current_time - last_ai_run >= SCHEDULER_PERIOD_SEC:
                states, current_hour = lsa.step(dev_state)
                last_ai_run = current_time

            time.sleep(1)

    except KeyboardInterrupt:
        print("\nDa dung he thong.")
        dev_mgr.client.loop_stop()

if __name__ == "__main__":
    main()