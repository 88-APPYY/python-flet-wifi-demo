import subprocess
import platform
import re
import os

def _smart_decode(raw_bytes):
    """智能解码字节，尝试多种编码方式
    
    尝试顺序: UTF-8 -> GBK/CP936 -> Latin-1 (兜底)
    """
    if raw_bytes is None:
        return ""
    
    if isinstance(raw_bytes, str):
        return raw_bytes
        
    encodings_to_try = [
        'utf-8',
        'gbk',
        'cp936',
        'utf-8-sig',
        'latin-1',
    ]
    
    for encoding in encodings_to_try:
        try:
            return raw_bytes.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    
    return raw_bytes.decode('utf-8', errors='replace')


def _run(cmd, text_mode=True):
    """执行命令并返回结果
    
    Args:
        cmd: 命令列表
        text_mode: 是否返回文本（如果为 False，返回原始字节，用于后续智能解码）
    """
    if text_mode:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    else:
        proc = subprocess.run(cmd, capture_output=True)
        return proc.returncode, proc.stdout, proc.stderr


def _run_windows(cmd):
    """Windows 专用的命令执行，使用智能解码处理编码问题"""
    rc, stdout_bytes, stderr_bytes = _run(cmd, text_mode=False)
    stdout = _smart_decode(stdout_bytes)
    stderr = _smart_decode(stderr_bytes)
    return rc, stdout.strip() if stdout else "", stderr.strip() if stderr else ""

def _mac_wifi_device():
    rc, out, err = _run(["/usr/sbin/networksetup", "-listallhardwareports"])
    if rc != 0 or not out:
        return ""
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if line.strip() in ("Hardware Port: Wi-Fi", "Hardware Port: AirPort"):
            for j in range(i + 1, min(i + 6, len(lines))):
                m = re.match(r"Device:\s*(\S+)", lines[j].strip())
                if m:
                    return m.group(1)
    return ""

def get_known_wifi_ssids():
    system = platform.system()
    if system != "Darwin":
        return []
    device = _mac_wifi_device()
    if not device:
        return []
    rc, out, err = _run(["/usr/sbin/networksetup", "-listpreferredwirelessnetworks", device])
    if rc != 0 or not out:
        return []
    lines = out.splitlines()
    if len(lines) <= 1:
        return []
    ssids = []
    for line in lines[1:]:
        s = line.strip()
        if s:
            ssids.append(s)
    return ssids

def _scan_macos_system_profiler():
    rc, out, err = _run(["/usr/sbin/system_profiler", "SPAirPortDataType"])
    if rc != 0 or not out:
        return [], err or "system_profiler 扫描失败"

    wifi_list = []
    ssid = ""
    signal = None
    security = ""

    in_other = False
    for raw in out.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        if line.strip() == "Other Local Wi-Fi Networks:":
            in_other = True
            continue
        if in_other and re.match(r"^\s{4}\S.*:\s*$", line):
            if ssid:
                wifi_list.append(
                    {
                        "ssid": ssid,
                        "bssid": "-",
                        "signal": signal,
                        "security": security or "Unknown",
                    }
                )
            ssid = line.strip()[:-1]
            signal = None
            security = ""
            continue
        if not in_other or not ssid:
            continue

        m = re.match(r"^\s{6}Security:\s*(.+)$", line)
        if m:
            security = m.group(1).strip()
            continue
        m = re.match(r"^\s{6}Signal / Noise:\s*(-?\d+)\s*dBm\s*/\s*-?\d+\s*dBm\s*$", line)
        if m:
            signal = int(m.group(1))
            continue

    if ssid:
        wifi_list.append(
            {
                "ssid": ssid,
                "bssid": "-",
                "signal": signal,
                "security": security or "Unknown",
            }
        )

    return wifi_list, ""

def scan_wifi_list():
    """返回 (wifi_list, error_message)。error_message 为空字符串表示无错误。"""
    system = platform.system()
    wifi_list = []
    error_message = ""
    
    try:
        if system == "Darwin":
            airport_candidates = [
                "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport",
                "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/A/Resources/airport",
                "/System/Library/PrivateFrameworks/Apple80211.framework/Resources/airport",
            ]
            airport_cmd = next((p for p in airport_candidates if os.path.exists(p)), "")
            if not airport_cmd:
                wifi_list, err = _scan_macos_system_profiler()
                if wifi_list:
                    return sorted(wifi_list, key=lambda x: (x["signal"] is None, -(x["signal"] or -999))), ""
                return [], "未找到 macOS airport 工具，且 system_profiler 未能获取附近 Wi‑Fi。"

            rc, output, stderr = _run([airport_cmd, "-s"])
            if rc != 0:
                return [], f"Wi-Fi 扫描失败：{stderr or 'airport 返回非 0 状态码'}"
            if not output:
                return [], "Wi-Fi 扫描结果为空。请检查：Wi‑Fi 是否开启；系统设置→隐私与安全性→定位服务 是否允许当前运行宿主（Terminal/IDE/你的 App）。"

            lines = output.splitlines()
            if len(lines) <= 1:
                return [], "Wi-Fi 扫描结果为空。请检查定位服务权限。"

            pat = re.compile(
                r"^(?P<ssid>.+?)\s+"
                r"(?P<bssid>(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s+"
                r"(?P<rssi>-?\d+)\s+"
                r"(?P<channel>\S+)\s+"
                r"(?P<ht>[YN])\s+"
                r"(?P<cc>[A-Z]{2})\s*"
                r"(?P<security>.*)$"
            )

            for line in lines[1:]:
                line = line.rstrip()
                if not line:
                    continue
                m = pat.match(line)
                if not m:
                    continue
                ssid = (m.group("ssid") or "").strip()
                bssid = m.group("bssid")
                signal = int(m.group("rssi"))
                security = (m.group("security") or "").strip() or "Open"
                if not ssid:
                    ssid = "<隐藏网络>"
                if not any(w["ssid"] == ssid for w in wifi_list):
                    wifi_list.append(
                        {
                            "ssid": ssid,
                            "bssid": bssid,
                            "signal": signal,
                            "security": security,
                        }
                    )
                        
        elif system == "Windows":
            rc, output, stderr = _run_windows(["netsh", "wlan", "show", "networks", "mode=bssid"])
            if rc != 0:
                return [], f"Wi-Fi 扫描失败：{stderr or 'netsh 返回非 0 状态码'}"
            
            current_ssid = ""
            current_security = ""
            
            for line in output.split('\n'):
                line = line.strip()
                if line.startswith("SSID"):
                    current_ssid = line.split(":")[1].strip()
                elif line.startswith("身份验证") or line.startswith("Authentication"):
                    current_security = line.split(":")[1].strip()
                elif line.startswith("BSSID"):
                    bssid = line.split(":")[1].strip()
                elif line.startswith("信号") or line.startswith("Signal"):
                    signal_percent = int(line.split(":")[1].strip().replace("%", ""))
                    signal_dbm = (signal_percent / 2) - 100
                    
                    if current_ssid and not any(w['ssid'] == current_ssid for w in wifi_list):
                        wifi_list.append({
                            "ssid": current_ssid,
                            "bssid": bssid,
                            "signal": int(signal_dbm),
                            "security": current_security
                        })
                        
        elif system == "Linux":
            output = subprocess.check_output(["nmcli", "-t", "-f", "SSID,BSSID,SIGNAL,SECURITY", "dev", "wifi"], text=True)
            
            for line in output.split('\n'):
                if not line.strip() or line.startswith('--'):
                    continue
                    
                parts = line.split(':')
                if len(parts) >= 4:
                    ssid = parts[0]
                    bssid = ":".join(parts[1:7])
                    signal_percent = int(parts[7])
                    security = ":".join(parts[8:])
                    
                    signal_dbm = (signal_percent / 2) - 100
                    
                    if ssid and not any(w['ssid'] == ssid for w in wifi_list):
                        wifi_list.append({
                            "ssid": ssid,
                            "bssid": bssid,
                            "signal": int(signal_dbm),
                            "security": security if security else "Open"
                        })
                        
    except Exception as e:
        return [], f"获取 Wi-Fi 列表失败: {e}"

    return sorted(wifi_list, key=lambda x: x["signal"], reverse=True), error_message

def get_wifi_list():
    wifi_list, _ = scan_wifi_list()
    return wifi_list

def get_wifi_password(ssid):
    """尝试获取已保存的 Wi-Fi 密码"""
    system = platform.system()
    
    try:
        if system == "Darwin":
            # macOS: security find-generic-password
            output = subprocess.check_output(
                ["security", "find-generic-password", "-D", "AirPort network password", "-a", ssid, "-w"],
                text=True, stderr=subprocess.DEVNULL
            )
            return output.strip()
            
        elif system == "Windows":
            rc, output, stderr = _run_windows(
                ["netsh", "wlan", "show", "profile", f"name={ssid}", "key=clear"]
            )
            if rc != 0:
                return ""
            for line in output.split('\n'):
                if "关键内容" in line or "Key Content" in line:
                    return line.split(":")[1].strip()
                    
        elif system == "Linux":
            output = subprocess.check_output(
                ["nmcli", "-s", "-g", "802-11-wireless-security.psk", "connection", "show", ssid],
                text=True, stderr=subprocess.DEVNULL
            )
            return output.strip()
            
    except Exception:
        pass
        
    return ""

def connect_wifi(ssid: str, password: str):
    system = platform.system()
    ssid = (ssid or "").strip()
    password = (password or "").strip()
    if not ssid:
        return False, "SSID 为空"

    try:
        if system == "Darwin":
            device = _mac_wifi_device()
            if not device:
                return False, "未找到 Wi‑Fi 网卡设备"
            cmd = ["/usr/sbin/networksetup", "-setairportnetwork", device, ssid]
            if password:
                cmd.append(password)
            rc, out, err = _run(cmd)
            if rc == 0:
                return True, ""
            return False, err or out or "连接失败"

        if system == "Windows":
            return False, "Windows 连接暂未实现"

        if system == "Linux":
            return False, "Linux 连接暂未实现"

    except Exception as e:
        return False, str(e)

    return False, "不支持的系统"

def get_connected_wifi():
    """获取当前已连接的 Wi-Fi 网络 SSID"""
    system = platform.system()
    
    try:
        if system == "Darwin":
            airport_candidates = [
                "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport",
                "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/A/Resources/airport",
                "/System/Library/PrivateFrameworks/Apple80211.framework/Resources/airport",
            ]
            airport_cmd = next((p for p in airport_candidates if os.path.exists(p)), "")
            if airport_cmd:
                rc, out, err = _run([airport_cmd, "-I"])
                if rc == 0 and out:
                    for line in out.splitlines():
                        line = line.strip()
                        if line.startswith("SSID:"):
                            ssid = line.split(":", 1)[1].strip()
                            return ssid if ssid and ssid != "off" else None
                            
            device = _mac_wifi_device()
            if device:
                rc, out, err = _run(["/usr/sbin/networksetup", "-getairportnetwork", device])
                if rc == 0 and out:
                    if "Current Wi-Fi Network" in out:
                        ssid = out.split(":", 1)[1].strip()
                        return ssid if ssid else None
                        
        elif system == "Windows":
            rc, output, stderr = _run_windows(["netsh", "wlan", "show", "interfaces"])
            if rc != 0:
                return None
            current_ssid = None
            for line in output.split('\n'):
                line = line.strip()
                if ("SSID" in line and "BSSID" not in line) or line.startswith("SSID"):
                    if ":" in line:
                        ssid = line.split(":", 1)[1].strip()
                        if ssid:
                            current_ssid = ssid
            return current_ssid
            
        elif system == "Linux":
            try:
                output = subprocess.check_output(
                    ["nmcli", "-t", "-f", "GENERAL.CONNECTION", "dev", "status"],
                    text=True
                )
                for line in output.split('\n'):
                    line = line.strip()
                    if line and ":" in line:
                        conn_name = line.split(":", 1)[1].strip()
                        if conn_name and conn_name != "--":
                            return conn_name
            except:
                pass
                
            try:
                output = subprocess.check_output(["iwgetid", "-r"], text=True)
                ssid = output.strip()
                return ssid if ssid else None
            except:
                pass
                
    except Exception:
        pass
        
    return None


def get_ip_details(interface_name=None):
    """获取 IP 详情：IP 地址、子网掩码、网关、DNS 服务器"""
    system = platform.system()
    result = {
        "ip_address": "",
        "subnet_mask": "",
        "gateway": "",
        "dns_servers": [],
        "interface": ""
    }
    
    try:
        if system == "Darwin":
            device = interface_name or _mac_wifi_device()
            if device:
                result["interface"] = device
                
                rc, out, err = _run(["/usr/sbin/networksetup", "-getinfo", device])
                if rc == 0 and out:
                    for line in out.splitlines():
                        line = line.strip()
                        if line.startswith("IP address:"):
                            result["ip_address"] = line.split(":", 1)[1].strip()
                        elif line.startswith("Subnet mask:"):
                            result["subnet_mask"] = line.split(":", 1)[1].strip()
                        elif line.startswith("Router:"):
                            result["gateway"] = line.split(":", 1)[1].strip()
                            
                rc, out, err = _run(["/usr/sbin/networksetup", "-getdnsservers", device])
                if rc == 0 and out:
                    for line in out.splitlines():
                        line = line.strip()
                        if line and "there aren't any" not in line.lower() and ":" not in line:
                            result["dns_servers"].append(line)
                            
        elif system == "Windows":
            rc, output, stderr = _run_windows(["ipconfig", "/all"])
            if rc != 0:
                return result
            
            lines = output.split('\n')
            in_wireless_section = False
            current_interface = ""
            
            for i, line in enumerate(lines):
                line = line.strip()
                
                if not line:
                    continue
                    
                if ("无线局域网适配器" in line or "Wi-Fi" in line or "Wireless" in line) and ":" in line:
                    in_wireless_section = True
                    if ":" in line:
                        current_interface = line.split(":")[0].strip()
                    result["interface"] = current_interface
                    continue
                    
                if in_wireless_section and line and not line.startswith(" ") and ":" in line:
                    if ("以太网适配器" in line or "Ethernet" in line):
                        in_wireless_section = False
                        continue
                        
                if in_wireless_section:
                    if ("IPv4 地址" in line or "IPv4 Address" in line) and "%" not in line:
                        if ":" in line:
                            ip = line.split(":", 1)[1].strip().replace("(首选)", "").replace("(Preferred)", "").strip()
                            result["ip_address"] = ip
                    elif ("子网掩码" in line or "Subnet Mask" in line):
                        if ":" in line:
                            mask = line.split(":", 1)[1].strip()
                            result["subnet_mask"] = mask
                    elif ("默认网关" in line or "Default Gateway" in line):
                        if ":" in line:
                            gw = line.split(":", 1)[1].strip()
                            if gw and "%" not in gw:
                                result["gateway"] = gw
                    elif ("DNS 服务器" in line or "DNS Servers" in line):
                        if ":" in line:
                            dns = line.split(":", 1)[1].strip()
                            if dns and "%" not in dns:
                                result["dns_servers"].append(dns)
                        j = i + 1
                        while j < len(lines):
                            next_line = lines[j].strip()
                            if next_line and ":" not in next_line and "%" not in next_line:
                                if next_line and next_line.replace(".", "").isdigit():
                                    result["dns_servers"].append(next_line)
                                j += 1
                            else:
                                break
                                
        elif system == "Linux":
            try:
                output = subprocess.check_output(
                    ["nmcli", "-t", "-f", "IP4.ADDRESS,IP4.GATEWAY,IP4.DNS", "dev", "show"],
                    text=True
                )
                for line in output.splitlines():
                    line = line.strip()
                    if line.startswith("IP4.ADDRESS"):
                        parts = line.split(":", 1)
                        if len(parts) > 1:
                            addr_part = parts[1].strip()
                            if "/" in addr_part:
                                ip, prefix = addr_part.split("/", 1)
                                result["ip_address"] = ip.strip()
                    elif line.startswith("IP4.GATEWAY"):
                        parts = line.split(":", 1)
                        if len(parts) > 1:
                            result["gateway"] = parts[1].strip()
                    elif line.startswith("IP4.DNS"):
                        parts = line.split(":", 1)
                        if len(parts) > 1:
                            dns_list = parts[1].strip().split()
                            result["dns_servers"] = dns_list
            except:
                pass
                
            if not result["ip_address"]:
                try:
                    import socket
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.connect(("8.8.8.8", 80))
                    result["ip_address"] = s.getsockname()[0]
                    s.close()
                except:
                    pass
                    
    except Exception as e:
        print(f"获取 IP 详情失败: {e}")
        
    return result


def generate_wifi_qr_content(ssid, password, security="WPA"):
    """生成 Wi-Fi 连接二维码的内容字符串
    
    格式: WIFI:T:<加密类型>;S:<SSID>;P:<密码>;H:<是否隐藏>;;
    """
    if not ssid:
        return ""
        
    def escape_qr_value(value):
        """转义 QR 码中的特殊字符: 反斜杠、分号、逗号、冒号"""
        if not value:
            return value
        special_chars = ['\\', ';', ',', ':']
        for char in special_chars:
            value = value.replace(char, '\\' + char)
        return value
    
    ssid_escaped = escape_qr_value(ssid)
    password_escaped = escape_qr_value(password) if password else ""
    
    if not password or security == "Open":
        security_type = "nopass"
        password_part = ""
    else:
        security_type = "WPA"
        password_part = f"P:{password_escaped};"
        
    qr_content = f"WIFI:T:{security_type};S:{ssid_escaped};{password_part};;"
    return qr_content


def generate_wifi_qr_image(ssid, password, security="WPA", output_path=None):
    """生成 Wi-Fi 连接二维码图片
    
    Args:
        ssid: Wi-Fi 名称
        password: Wi-Fi 密码
        security: 加密类型 (WPA, Open 等)
        output_path: 输出图片路径，如果为 None 则返回 PIL Image 对象
    
    Returns:
        如果 output_path 为 None，返回 PIL Image 对象
        如果 output_path 指定，返回 (成功与否 (bool, error_message)
    """
    try:
        import qrcode
        from qrcode.image.pil import PilImage
        
        qr_content = generate_wifi_qr_content(ssid, password, security)
        if not qr_content:
            if output_path:
                return False, "SSID 不能为空"
            return None
        
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(qr_content)
        qr.make(fit=True)
        
        img = qr.make_image(fill_color="black", back_color="white", image_factory=PilImage)
        
        if output_path:
            img.save(output_path)
            return True, ""
        else:
            return img
            
    except ImportError:
        if output_path:
            return False, "请先安装 qrcode 库: pip install qrcode[pil]"
        return None
    except Exception as e:
        if output_path:
            return False, f"生成二维码失败: {str(e)}"
        return None


if __name__ == "__main__":
    print("正在扫描 Wi-Fi...")
    wifis = get_wifi_list()
    for w in wifis:
        print(f"{w['ssid']} - {w['signal']}dBm - {w['security']}")
        
    print("\n当前已连接的 Wi-Fi:")
    connected = get_connected_wifi()
    print(connected if connected else "未连接")
    
    print("\nIP 详情:")
    ip_details = get_ip_details()
    print(f"接口: {ip_details['interface']}")
    print(f"IP 地址: {ip_details['ip_address']}")
    print(f"子网掩码: {ip_details['subnet_mask']}")
    print(f"网关: {ip_details['gateway']}")
    print(f"DNS 服务器: {', '.join(ip_details['dns_servers'])}")
