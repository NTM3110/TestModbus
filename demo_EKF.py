import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

# ==========================
# CẤU HÌNH BAN ĐẦU
# ==========================
dt = 1.0  # chu kỳ lấy mẫu (s)
Qn_Ah = 100.0
Qn_As = Qn_Ah * 3600.0  # quy đổi sang A·s

# Tham số OCV tuyến tính + bù nhiệt
V_cutoff = 1.85
V_float = 2.25
DeltaV = V_float - V_cutoff
alpha_temp = 3.5e-3  # V/°C

# Tham số RC
R1 = 0.00083      # ohm
tau = 20.0        # s
C1 = tau / R1     # F
# R0 khởi tạo
R0 = 0.005        # ohm (giá trị thực tế 2–20 mΩ)

# Giới hạn
R0_min, R0_max = 1e-4, 0.5

# ==========================
# THAM SỐ EKF
# ==========================
P = np.diag([0.1**2, 0.02**2])  # hiệp phương sai ban đầu
Q = np.diag([1e-8, 1e-5])       # nhiễu quá trình
R_meas = (0.01)**2              # nhiễu đo lường (10 mV)

H = np.array([[DeltaV, -1.0]])  # Jacobian đo lường (1x2)

# Tham số R0 cập nhật online
window = 30
alpha_EMA = 0.03
min_dI = 0.2
rate_limit = 0.2  # ±20% mỗi chu kỳ

def clamp(x, lo, hi):
    return np.clip(x, lo, hi)

# ==========================
# HÀM EKF BẬC 2 + R0 ONLINE
# ==========================
def ekf_r0_online(Ut, I, T, dt=1.0):
    N = len(Ut)
    SoC = np.zeros(N)
    Vp = np.zeros(N)
    R0_hist = np.zeros(N)

    # Khởi tạo trạng thái ban đầu
    SoC[0] = clamp((Ut[0] - V_cutoff) / DeltaV, 0, 1)
    Vp[0] = 0.0
    R0_hist[0] = R0
    x = np.array([SoC[0], Vp[0]])

    global P

    # Tính sai phân ban đầu
    dU = np.diff(Ut)
    dI = np.diff(I)

    for k in range(1, N):
        # --- Ước lượng R0 (Least Squares trong cửa sổ) ---
        if k > window:
            du = dU[k-window:k]
            di = dI[k-window:k]
            mask = np.abs(di) > min_dI
            if np.sum(mask) >= 3:
                denom = np.sum(di[mask] ** 2)
                if denom > 1e-12:
                    R0_new = -np.sum(du[mask] * di[mask]) / denom
                    if np.isfinite(R0_new) and (R0_min <= R0_new <= R0_max):
                        R0_smooth = alpha_EMA * R0_new + (1 - alpha_EMA) * R0
                        max_change = R0 * rate_limit
                        R0_smooth = clamp(R0_smooth, R0 - max_change, R0 + max_change)
                        R0 = clamp(R0_smooth, R0_min, R0_max)
        R0_hist[k] = R0

        # --- Bước dự đoán ---
        SoC_pred = x[0] - (I[k-1] * dt) / Qn_As
        Vp_pred = x[1] + dt * (-x[1]/(R1*C1) + I[k-1]/C1)
        x_pred = np.array([SoC_pred, Vp_pred])

        F = np.array([[1.0, 0.0],
                      [0.0, 1.0 - dt/(R1*C1)]])
        P = F @ P @ F.T + Q

        # --- Bước cập nhật ---
        OCV_pred = V_cutoff + x_pred[0] * DeltaV + alpha_temp * (T[k] - 25.0)
        y_pred = OCV_pred - x_pred[1] - I[k] * R0
        nu = Ut[k] - y_pred  # sai số đo lường

        S = H @ P @ H.T + R_meas
        K = (P @ H.T) / S
        x = x_pred + K.flatten() * nu
        P = (np.eye(2) - K @ H) @ P
        P = 0.5 * (P + P.T)  # symmetrize

        x[0] = clamp(x[0], 0, 1)
        SoC[k], Vp[k] = x[0], x[1]

    return SoC, Vp, R0_hist

# ==========================
# DEMO VỚI DỮ LIỆU GIẢ
# ==========================
if __name__ == "__main__":
    t = np.arange(0, 600, dt)
    I = np.zeros_like(t)
    I[50:150] = 10
    I[300:400] = 5
    T = np.ones_like(t) * 25
    Ut = 2.1 - 0.005 * I - 0.02 * np.convolve(I, np.exp(-np.arange(0,50)/20), mode="same") / 50

    SoC_est, Vp_est, R0_est = ekf_r0_online(Ut, I, T)

    plt.figure()
    plt.subplot(3,1,1)
    plt.plot(t, Ut, label='Ut (V)')
    plt.ylabel('Voltage (V)')
    plt.legend()

    plt.subplot(3,1,2)
    plt.plot(t, SoC_est, label='SoC estimate')
    plt.ylabel('SoC')
    plt.legend()

    plt.subplot(3,1,3)
    plt.plot(t, R0_est*1e3, label='R0 online (mΩ)')
    plt.ylabel('R0 (mΩ)')
    plt.xlabel('Time (s)')
    plt.legend()
    plt.tight_layout()
    plt.show()
