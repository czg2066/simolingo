#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import psutil
import smtplib
from email.message import EmailMessage
import datetime
import socket
import os, argparse

# --- 邮件和警报配置 (请在此处修改为你自己的信息) ---

# 警报阈值 (单位: GB)
# 当物理内存 + 虚拟内存的总使用量超过这个值时，发送邮件
parser = argparse.ArgumentParser()
parser.add_argument('-r', '--ram_ts', type=float, help='物理内存警报阈值')
parser.add_argument('-s', '--swap_ts', type=float, help='警报阈值')
args = parser.parse_args()
RAM_THRESHOLD_GB = args.ram_ts
SWAP_THRESHOLD_GB = args.swap_ts

# SMTP 服务器配置 (以 Gmail 为例)
# 如果你使用其他邮箱，请修改为对应的服务器和端口
SMTP_SERVER = 'smtp.qq.com'
SMTP_PORT = 465  # 使用 SSL 的端口

# 发件人邮箱信息
# 重要提示：为了安全，强烈建议使用环境变量来存储密码，而不是直接写在代码里。
# 在终端中设置环境变量: export EMAIL_PASSWORD="你的应用专用密码"
SENDER_EMAIL = '1791787663@qq.com'  # 你的发件邮箱
SENDER_PASSWORD = 'ghlfxvbhjotobjgf' # 从环境变量读取密码

# 收件人邮箱
RECIPIENT_EMAIL = '2726606755@qq.com' # 你的收件邮箱

# --- 脚本核心逻辑 ---

def get_memory_usage_gb():
    """获取物理内存和虚拟内存的总使用量 (GB)"""
    ram = psutil.virtual_memory()
    swap = psutil.swap_memory()

    ram_used_gb = ram.used / (1024**3)
    swap_used_gb = swap.used / (1024**3)
    total_used_gb = ram_used_gb + swap_used_gb

    return total_used_gb, ram_used_gb, swap_used_gb

def send_alert_email(total_used_gb, ram_used_gb, swap_used_gb):
    """发送警报邮件"""
    if not SENDER_PASSWORD:
        print("错误：环境变量 'EMAIL_PASSWORD' 未设置，无法发送邮件。")
        return

    hostname = socket.gethostname()
    subject = f"【内存警报】服务器 {hostname} 内存使用超限！"
    
    body = f"""
您好,

检测到服务器 {hostname} 的内存使用已超过阈值。

警报阈值: {RAM_THRESHOLD_GB+SWAP_THRESHOLD_GB:.2f} GB
当前总使用量: {total_used_gb:.2f} GB

详细信息:
- 物理内存(RAM)使用: {ram_used_gb:.2f} GB
- 虚拟内存(Swap)使用: {swap_used_gb:.2f} GB
- 检测时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

请及时检查服务器状态。
"""

    # 创建邮件对象
    msg = EmailMessage()
    msg.set_content(body)
    msg['Subject'] = subject
    msg['From'] = SENDER_EMAIL
    msg['To'] = RECIPIENT_EMAIL

    # 发送邮件
    try:
        print("正在尝试连接到 SMTP 服务器...")
        with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.send_message(msg)
            print(f"邮件发送成功！收件人: {RECIPIENT_EMAIL}")
    except Exception as e:
        print(f"邮件发送失败: {e}")

def main():
    """主函数"""
    print(f"[{datetime.datetime.now()}] 开始检查内存使用情况...")
    total_used_gb, ram_used_gb, swap_used_gb = get_memory_usage_gb()
    
    print(f"当前总使用量: {total_used_gb:.2f} GB (RAM: {ram_used_gb:.2f} GB, Swap: {swap_used_gb:.2f} GB)")
    print(f"警报阈值: {RAM_THRESHOLD_GB+SWAP_THRESHOLD_GB:.2f} GB")

    if ram_used_gb > RAM_THRESHOLD_GB and swap_used_gb > SWAP_THRESHOLD_GB:
        print(f"警告：内存使用量 ({total_used_gb:.2f} GB) 已超过阈值 ({RAM_THRESHOLD_GB+SWAP_THRESHOLD_GB:.2f} GB)。")
        send_alert_email(total_used_gb, ram_used_gb, swap_used_gb)
    else:
        print("内存使用正常，无需操作。")

if __name__ == "__main__":
    main()

