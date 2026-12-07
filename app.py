import datetime
import json
import os
import re
import shutil
import requests
import streamlit as st

# ==========================================
# ページ基本設定
# ==========================================
st.set_page_config(
    page_title="音声編集（MA）業務アシスタント",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# 曜日変換ヘルパー
WEEKDAY_JP = ["月", "火", "水", "木", "金", "土", "日"]

def format_date_jp(d: datetime.date) -> str:
    """日付を '11/3（火）' のような曜日付きフォーマットに変換"""
    weekday = WEEKDAY_JP[d.weekday()]
    return f"{d.month}/{d.day}（{weekday}）"

# ==========================================
# Google ドライブ / 外部フォルダ自動同期設定・処理
# ==========================================
SYNC_CONFIG_FILE = os.path.join(os.path.dirname(__file__), "sync_config.json")
DEFAULT_SYNC_DIR = r"G:\マイドライブ\KO SUTUDIO_仕事用\見積もりアシスタント"
DEFAULT_GAS_URL = "https://script.google.com/macros/s/AKfycbxRl4PpirIUUuhnK7SlQlx40g5wiSYi7u4Le_phPQflhhn2oWgQJS0PF3xi1S2owVOiFw/exec"

def resolve_sync_dir(configured_dir: str = "") -> str:
    """
    Windows / Mac のGoogleドライブフォルダを自動探索・解決する
    """
    # 1. ユーザー手動設定のパスが存在すれば最優先
    if configured_dir and os.path.exists(configured_dir):
        return configured_dir

    # 2. Windows 標準の G:\マイドライブ
    win_default = r"G:\マイドライブ\KO SUTUDIO_仕事用\見積もりアシスタント"
    if os.path.exists(win_default):
        return win_default

    # 3. Windows の他ドライブレター (D〜Z)
    for d in ["D", "E", "F", "H", "I", "J", "K"]:
        cand = f"{d}:\\マイドライブ\\KO SUTUDIO_仕事用\\見積もりアシスタント"
        if os.path.exists(cand):
            return cand

    user_home = os.path.expanduser("~")
    # 4. Windows ユーザーフォルダ配下のGoogle Drive
    for sub in ["Google Drive", "Google ドライブ"]:
        cand_win_user = os.path.join(user_home, sub, "KO SUTUDIO_仕事用", "見積もりアシスタント")
        if os.path.exists(cand_win_user):
            return cand_win_user

    # 5. Mac: ~/Library/CloudStorage/GoogleDrive-* 配下の自動探索
    cloud_storage = os.path.join(user_home, "Library", "CloudStorage")
    if os.path.exists(cloud_storage):
        try:
            for entry in os.listdir(cloud_storage):
                if entry.startswith("GoogleDrive-") or "Google" in entry:
                    for sub in ["マイドライブ", "My Drive", "共有ドライブ"]:
                        mac_path = os.path.join(cloud_storage, entry, sub, "KO SUTUDIO_仕事用", "見積もりアシスタント")
                        if os.path.exists(mac_path):
                            return mac_path
                        # 親フォルダ KO SUTUDIO_仕事用 があれば自動作成
                        parent = os.path.join(cloud_storage, entry, sub, "KO SUTUDIO_仕事用")
                        if os.path.exists(parent):
                            os.makedirs(mac_path, exist_ok=True)
                            return mac_path
        except Exception:
            pass

    # 6. Mac: /Volumes/GoogleDrive 配下の自動探索
    vol_gd = "/Volumes/GoogleDrive"
    if os.path.exists(vol_gd):
        for sub in ["マイドライブ", "My Drive"]:
            vol_path = os.path.join(vol_gd, sub, "KO SUTUDIO_仕事用", "見積もりアシスタント")
            if os.path.exists(vol_path):
                return vol_path

    # 7. Mac ユーザーディレクトリ直下 Google Drive
    for sub in ["Google Drive", "Google ドライブ"]:
        mac_home_gd = os.path.join(user_home, sub, "KO SUTUDIO_仕事用", "見積もりアシスタント")
        if os.path.exists(mac_home_gd):
            return mac_home_gd

    return ""

def load_sync_config() -> dict:
    default_cfg = {
        "sync_dir": DEFAULT_SYNC_DIR,
        "auto_sync": True,
        "gas_url": ""
    }
    if not os.path.exists(SYNC_CONFIG_FILE):
        return default_cfg
    try:
        with open(SYNC_CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {**default_cfg, **data}
            return default_cfg
    except Exception:
        return default_cfg

def save_sync_config(cfg: dict):
    try:
        cur = load_sync_config()
        cur.update(cfg)
        with open(SYNC_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def get_gas_url() -> str:
    """
    Streamlit Secrets / 設定ファイル / セッション状態 / デフォルト定数から
    Google Apps Script (GAS) Web APIのURLを取得する
    """
    try:
        if hasattr(st, "secrets"):
            for key in ["GAS_SYNC_URL", "gas_sync_url", "GAS_URL", "gas_url"]:
                if key in st.secrets:
                    val = str(st.secrets[key]).strip()
                    if val.startswith("http"):
                        return val
    except Exception:
        pass

    cfg = load_sync_config()
    conf_url = cfg.get("gas_url", "").strip()
    if conf_url.startswith("http"):
        return conf_url

    session_url = st.session_state.get("gas_url_custom", "").strip()
    if session_url.startswith("http"):
        return session_url

    return DEFAULT_GAS_URL

def fetch_from_gas(data_type: str) -> any:
    """GAS Web APIから指定種別のデータを取得（タイムアウト6秒）"""
    url = get_gas_url()
    if not url:
        return None
    try:
        resp = requests.get(url, params={"type": data_type}, timeout=6)
        if resp.status_code == 200 and resp.text.strip():
            return resp.json()
    except Exception:
        pass
    return None

def save_to_gas(data_type: str, data: any) -> tuple[bool, str]:
    """GAS Web APIへデータを保存（タイムアウト8秒）"""
    url = get_gas_url()
    if not url:
        return False, "GAS URLが未設定です"
    try:
        payload = json.dumps(data, ensure_ascii=False)
        resp = requests.post(
            url,
            params={"type": data_type},
            data=payload.encode("utf-8"),
            headers={"Content-Type": "text/plain; charset=utf-8"},
            timeout=8
        )
        if resp.status_code == 200:
            return True, "クラウド同期完了"
        return False, f"HTTPエラー: {resp.status_code}"
    except Exception as e:
        return False, f"通信エラー: {e}"

def get_active_sync_dir() -> str:
    cfg = load_sync_config()
    conf_dir = cfg.get("sync_dir", "").strip()
    return resolve_sync_dir(conf_dir)

def get_or_restore_cloud_projects_file(sync_dir: str) -> str:
    cloud_file = os.path.join(sync_dir, "projects_data.json")
    if os.path.exists(cloud_file):
        return cloud_file
    try:
        candidates = []
        for f in os.listdir(sync_dir):
            if (f.startswith("backup_projects_") or f.startswith("ma_assistant_projects_")) and f.endswith(".json"):
                candidates.append(f)
        if candidates:
            candidates.sort(reverse=True)
            latest_backup = os.path.join(sync_dir, candidates[0])
            shutil.copy2(latest_backup, cloud_file)
            return cloud_file
    except Exception:
        pass
    return cloud_file

def sync_backup_to_dir(target_dir: str) -> tuple[bool, str]:
    if not target_dir or not os.path.exists(target_dir):
        return False, "指定された同期先フォルダが見つかりません。"
    try:
        if os.path.exists(PROJECTS_FILE):
            dest_proj = os.path.join(target_dir, "projects_data.json")
            shutil.copy2(PROJECTS_FILE, dest_proj)
        if os.path.exists(SIGNATURES_FILE):
            dest_sig = os.path.join(target_dir, "signatures_data.json")
            shutil.copy2(SIGNATURES_FILE, dest_sig)
        if os.path.exists(PROGRAMS_FILE):
            dest_prog = os.path.join(target_dir, "custom_programs.json")
            shutil.copy2(PROGRAMS_FILE, dest_prog)
        today_str = datetime.date.today().strftime("%Y%m%d")
        dest_dated = os.path.join(target_dir, f"backup_projects_{today_str}.json")
        if os.path.exists(PROJECTS_FILE):
            shutil.copy2(PROJECTS_FILE, dest_dated)
        return True, "Googleドライブと同期完了しました！"
    except Exception as e:
        return False, f"同期エラー: {e}"

def restore_from_sync_dir(target_dir: str) -> tuple[bool, str]:
    if not target_dir or not os.path.exists(target_dir):
        return False, "指定された同期先フォルダが見つかりません。"
    src_proj = get_or_restore_cloud_projects_file(target_dir)
    if not os.path.exists(src_proj):
        return False, "同期先に案件データが見つかりません。"
    try:
        shutil.copy2(src_proj, PROJECTS_FILE)
        src_sig = os.path.join(target_dir, "signatures_data.json")
        if os.path.exists(src_sig):
            shutil.copy2(src_sig, SIGNATURES_FILE)
        src_prog = os.path.join(target_dir, "custom_programs.json")
        if os.path.exists(src_prog):
            shutil.copy2(src_prog, PROGRAMS_FILE)
        return True, "Googleドライブのデータから最新状態に復元しました！"
    except Exception as e:
        return False, f"復元エラー: {e}"

def sync_all_with_gas() -> tuple[bool, str]:
    """GAS経由で案件、署名、番組データをすべて双方向同期"""
    gas_url = get_gas_url()
    if not gas_url:
        return False, "GAS Web APIのURLが設定されていません。"
    try:
        # 1. 案件データ取得＆マージ＆再アップロード
        cloud_p = fetch_from_gas("projects")
        local_p = []
        if os.path.exists(PROJECTS_FILE):
            try:
                with open(PROJECTS_FILE, "r", encoding="utf-8") as f:
                    local_p = json.load(f)
            except Exception:
                pass
        if cloud_p and isinstance(cloud_p, list):
            merged = merge_projects(local_p, cloud_p)
        else:
            merged = local_p
        
        save_projects(merged)

        # 2. 署名データ
        cloud_s = fetch_from_gas("signatures")
        if cloud_s and isinstance(cloud_s, dict):
            save_signatures(cloud_s)
        else:
            local_s = load_signatures()
            save_to_gas("signatures", local_s)

        # 3. カスタム番組データ
        cloud_pr = fetch_from_gas("programs")
        if cloud_pr and isinstance(cloud_pr, list):
            save_custom_programs(cloud_pr)
        else:
            local_pr = load_custom_programs()
            save_to_gas("programs", local_pr)

        return True, "Googleドライブとの同期が完了しました！"
    except Exception as e:
        return False, f"同期エラー: {e}"

# ==========================================
# 固定単価番組（マスタデータ）の読み書き
# ==========================================
PROGRAMS_FILE = os.path.join(os.path.dirname(__file__), "custom_programs.json")

def load_custom_programs() -> list[dict]:
    default_programs = [
        {"name": "中島知子のおんせんさんぽ", "price": 3000}
    ]
    # 1. GAS Web同期チェック
    gas_url = get_gas_url()
    if gas_url and not st.session_state.get("_gas_prog_fetched", False):
        c_prog = fetch_from_gas("programs")
        st.session_state._gas_prog_fetched = True
        if c_prog and isinstance(c_prog, list):
            try:
                with open(PROGRAMS_FILE, "w", encoding="utf-8") as f:
                    json.dump(c_prog, f, ensure_ascii=False, indent=2)
                return c_prog
            except Exception:
                return c_prog

    # 2. PCローカル同期
    sync_dir = get_active_sync_dir()
    cloud_prog = os.path.join(sync_dir, "custom_programs.json") if sync_dir else ""
    if cloud_prog and os.path.exists(cloud_prog) and not os.path.exists(PROGRAMS_FILE):
        try:
            shutil.copy2(cloud_prog, PROGRAMS_FILE)
        except Exception:
            pass

    if not os.path.exists(PROGRAMS_FILE):
        try:
            with open(PROGRAMS_FILE, "w", encoding="utf-8") as f:
                json.dump(default_programs, f, ensure_ascii=False, indent=2)
        except Exception:
            return default_programs
        return default_programs
    try:
        with open(PROGRAMS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            return default_programs
    except Exception:
        return default_programs

def save_custom_programs(programs: list[dict]):
    try:
        with open(PROGRAMS_FILE, "w", encoding="utf-8") as f:
            json.dump(programs, f, ensure_ascii=False, indent=2)
    except Exception as e:
        st.error(f"番組データの保存に失敗しました: {e}")
    # GAS Webクラウド自動保存
    gas_url = get_gas_url()
    if gas_url:
        save_to_gas("programs", programs)
    # PCローカルGoogleドライブ自動保存
    sync_dir = get_active_sync_dir()
    if sync_dir:
        try:
            cloud_prog = os.path.join(sync_dir, "custom_programs.json")
            with open(cloud_prog, "w", encoding="utf-8") as f:
                json.dump(programs, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

# ==========================================
# 署名データ（本名 / ココナラ / ランサーズ）の読み書き
# ==========================================
SIGNATURES_FILE = os.path.join(os.path.dirname(__file__), "signatures_data.json")
SIG_OPTIONS = ["なし", "ココナラ用", "ランサーズ用", "本名・ビジネス用"]

def load_signatures() -> dict:
    default_sig = {
        "coconala": "MAクリエイター（ココナラ）",
        "lancers": "MAクリエイター（ランサーズ）",
        "realname": "山田 太郎\n音声編集・MAミキサー\nMail: info@example.com"
    }
    # 1. GAS Web同期チェック
    gas_url = get_gas_url()
    if gas_url and not st.session_state.get("_gas_sig_fetched", False):
        c_sig = fetch_from_gas("signatures")
        st.session_state._gas_sig_fetched = True
        if c_sig and isinstance(c_sig, dict):
            try:
                with open(SIGNATURES_FILE, "w", encoding="utf-8") as f:
                    json.dump(c_sig, f, ensure_ascii=False, indent=2)
                return c_sig
            except Exception:
                return c_sig

    # 2. PCローカル同期
    sync_dir = get_active_sync_dir()
    cloud_sig = os.path.join(sync_dir, "signatures_data.json") if sync_dir else ""
    if cloud_sig and os.path.exists(cloud_sig) and not os.path.exists(SIGNATURES_FILE):
        try:
            shutil.copy2(cloud_sig, SIGNATURES_FILE)
        except Exception:
            pass

    if not os.path.exists(SIGNATURES_FILE):
        try:
            with open(SIGNATURES_FILE, "w", encoding="utf-8") as f:
                json.dump(default_sig, f, ensure_ascii=False, indent=2)
        except Exception:
            return default_sig
        return default_sig
    try:
        with open(SIGNATURES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                if "lancers" not in data:
                    data["lancers"] = data.get("coconala", "MAクリエイター（ランサーズ）")
                return data
            return default_sig
    except Exception:
        return default_sig

def save_signatures(sig_data: dict):
    try:
        with open(SIGNATURES_FILE, "w", encoding="utf-8") as f:
            json.dump(sig_data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        st.error(f"署名データの保存に失敗しました: {e}")
    # GAS Webクラウド自動保存
    gas_url = get_gas_url()
    if gas_url:
        save_to_gas("signatures", sig_data)
    # PCローカルGoogleドライブ自動保存
    sync_dir = get_active_sync_dir()
    if sync_dir:
        try:
            cloud_sig = os.path.join(sync_dir, "signatures_data.json")
            with open(cloud_sig, "w", encoding="utf-8") as f:
                json.dump(sig_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

def get_signature_text(sig_type: str) -> str:
    if not sig_type or sig_type == "なし":
        return ""
    sigs = load_signatures()
    if sig_type in ["ココナラ用", "ココナラ・ランサーズ用"]:
        sig_body = sigs.get("coconala", "").strip()
    elif sig_type == "ランサーズ用":
        sig_body = sigs.get("lancers", sigs.get("coconala", "")).strip()
    elif sig_type == "本名・ビジネス用":
        sig_body = sigs.get("realname", "").strip()
    else:
        sig_body = ""
    if not sig_body:
        return ""
    return f"\n\n{sig_body}"

# ==========================================
# プロジェクト（案件データ）の読み書き・永続化 & クラウド自動同期
# ==========================================
PROJECTS_FILE = os.path.join(os.path.dirname(__file__), "projects_data.json")

def merge_projects(local_list: list[dict], cloud_list: list[dict]) -> list[dict]:
    merged_map = {}
    for p in cloud_list:
        if isinstance(p, dict) and "id" in p:
            merged_map[p["id"]] = p
    for p in local_list:
        if isinstance(p, dict) and "id" in p:
            pid = p["id"]
            if pid not in merged_map:
                merged_map[pid] = p
            else:
                c_up = merged_map[pid].get("updated_at", "")
                l_up = p.get("updated_at", "")
                if l_up > c_up:
                    merged_map[pid] = p
    merged = list(merged_map.values())
    merged.sort(key=lambda x: x.get("updated_at", x.get("created_at", "")), reverse=True)
    return merged

def load_projects() -> list[dict]:
    local_projects = []
    if os.path.exists(PROJECTS_FILE):
        try:
            with open(PROJECTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    local_projects = data
        except Exception:
            local_projects = []

    # 1. GAS Webクラウド自動同期（スマホ・別PC・タブレット等どこから開いても最新取得）
    gas_url = get_gas_url()
    if gas_url and not st.session_state.get("_gas_projects_fetched", False):
        st.session_state._gas_projects_fetched = True
        cloud_p = fetch_from_gas("projects")
        if cloud_p and isinstance(cloud_p, list):
            if not local_projects:
                local_projects = cloud_p
            else:
                local_projects = merge_projects(local_projects, cloud_p)
            try:
                with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
                    json.dump(local_projects, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

    # 2. GoogleドライブPCローカル自動連携チェック＆同期（Windows G:ドライブ等）
    sync_dir = get_active_sync_dir()
    if sync_dir:
        cloud_file = get_or_restore_cloud_projects_file(sync_dir)
        cloud_projects = []
        if os.path.exists(cloud_file):
            try:
                with open(cloud_file, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                    if isinstance(cdata, list):
                        cloud_projects = cdata
            except Exception:
                cloud_projects = []

        if cloud_projects and not local_projects:
            # 他のデバイスで作成されたデータを初回自動復元！
            local_projects = cloud_projects
            try:
                with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
                    json.dump(local_projects, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        elif cloud_projects and local_projects:
            # 双方向マージでどちらのデバイスで追加・編集された案件も維持
            merged = merge_projects(local_projects, cloud_projects)
            local_projects = merged
            try:
                with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
                    json.dump(merged, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
            try:
                with open(cloud_file, "w", encoding="utf-8") as f:
                    json.dump(merged, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        elif local_projects and not cloud_projects:
            # クラウド側に初回保存
            try:
                with open(cloud_file, "w", encoding="utf-8") as f:
                    json.dump(local_projects, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

    if not local_projects:
        default_samples = [
            {
                "id": "sample_proj_1",
                "name": "株式会社ABC 様 - YouTube対談動画 MA作業",
                "client_name": "株式会社ABC 様",
                "project_name": "YouTube対談動画 MA作業",
                "status": "🎧 制作中（初稿前）",
                "memo": "48kHz/24bit書き出し。BGM音量控えめで要望あり。",
                "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "quote_items": [
                    {"id": 1, "genre": "YouTube・配信", "duration": 20.0}
                ],
                "comm_data": {
                    "file_type": "初稿ミックス音源",
                    "pattern": "🎧 初稿・ラフミックス送付（確認依頼）",
                    "url": "https://63.gigafile.nu/1104-sample123456",
                    "url_meta": "DLキー: 1234 / 保持期限: 7日間",
                    "free_text": "声の聞き取りやすさを重視して整音・音量調整を行っております。BGMとのバランスをご確認ください。",
                    "closing": "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。"
                },
                "eval_data": {
                    "impression": "とてもスムーズ",
                    "appeal_flag": True
                }
            }
        ]
        try:
            with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
                json.dump(default_samples, f, ensure_ascii=False, indent=2)
        except Exception:
            return default_samples
        return default_samples

    return local_projects

def save_projects(projects: list[dict]):
    try:
        with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
            json.dump(projects, f, ensure_ascii=False, indent=2)
    except Exception as e:
        st.error(f"案件データの保存に失敗しました: {e}")

    # 1. GAS Webクラウドへ自動保存（Streamlit Cloud / Web環境から直接Googleドライブ更新）
    gas_url = get_gas_url()
    if gas_url:
        save_to_gas("projects", projects)

    # 2. GoogleドライブPCローカルへも常時自動保存
    sync_dir = get_active_sync_dir()
    if sync_dir:
        try:
            cloud_file = os.path.join(sync_dir, "projects_data.json")
            with open(cloud_file, "w", encoding="utf-8") as f:
                json.dump(projects, f, ensure_ascii=False, indent=2)
            today_str = datetime.date.today().strftime("%Y%m%d")
            dest_dated = os.path.join(sync_dir, f"backup_projects_{today_str}.json")
            with open(dest_dated, "w", encoding="utf-8") as f:
                json.dump(projects, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

# プロジェクトセッション管理の初期化
if "active_project_id" not in st.session_state:
    st.session_state.active_project_id = "new"

if "proj_client_name" not in st.session_state:
    st.session_state.proj_client_name = ""
if "proj_orig_client_name" not in st.session_state:
    st.session_state.proj_orig_client_name = ""
if "proj_client_honorific" not in st.session_state:
    st.session_state.proj_client_honorific = "様"
if "proj_project_name" not in st.session_state:
    st.session_state.proj_project_name = ""
if "proj_status" not in st.session_state:
    st.session_state.proj_status = "📝 お見積り中"
if "proj_memo" not in st.session_state:
    st.session_state.proj_memo = ""
if "proj_signature_type" not in st.session_state:
    st.session_state.proj_signature_type = "なし"

# 挨拶タイプ（リピート / 初回・新規）の選択肢
GREETING_OPTIONS = [
    "🤝 リピート・継続（いつもお世話になっております）",
    "✨ 初回・新規（はじめまして / お問い合わせ御礼）"
]
if "proj_greeting_type" not in st.session_state:
    st.session_state.proj_greeting_type = GREETING_OPTIONS[0]

# 各タブ同期用キーの初期化
for k in ["t1_client_name", "t2_client_name", "t3_client_name"]:
    if k not in st.session_state:
        st.session_state[k] = st.session_state.proj_client_name

for k in ["t1_client_honorific", "t2_client_honorific", "t3_client_honorific"]:
    if k not in st.session_state:
        st.session_state[k] = st.session_state.proj_client_honorific

for k in ["t1_project_name", "t2_project_name", "t3_project_name"]:
    if k not in st.session_state:
        st.session_state[k] = st.session_state.proj_project_name

for k in ["t1_sig_choice", "t2_sig_choice", "t3_sig_choice", "sb_sig_choice"]:
    if k not in st.session_state:
        st.session_state[k] = st.session_state.proj_signature_type

for k in ["t1_greeting_choice", "t2_greeting_choice", "t3_greeting_choice", "sb_greeting_choice"]:
    if k not in st.session_state:
        st.session_state[k] = st.session_state.proj_greeting_type

def sync_greeting_type(source_key: str):
    new_val = st.session_state.get(source_key, GREETING_OPTIONS[0])
    st.session_state.proj_greeting_type = new_val
    st.session_state.t1_greeting_choice = new_val
    st.session_state.t2_greeting_choice = new_val
    st.session_state.t3_greeting_choice = new_val
    st.session_state.sb_greeting_choice = new_val

def sync_signature_type(source_key: str):
    new_val = st.session_state.get(source_key, "なし")
    st.session_state.proj_signature_type = new_val
    st.session_state.t1_sig_choice = new_val
    st.session_state.t2_sig_choice = new_val
    st.session_state.t3_sig_choice = new_val
    st.session_state.sb_sig_choice = new_val

def sync_client_name(source_key: str):
    new_val = st.session_state.get(source_key, "")
    st.session_state.proj_client_name = new_val
    st.session_state.t1_client_name = new_val
    st.session_state.t2_client_name = new_val
    st.session_state.t3_client_name = new_val

def sync_client_honorific(source_key: str):
    new_val = st.session_state.get(source_key, "様")
    st.session_state.proj_client_honorific = new_val
    st.session_state.t1_client_honorific = new_val
    st.session_state.t2_client_honorific = new_val
    st.session_state.t3_client_honorific = new_val

def sync_project_name(source_key: str):
    new_val = st.session_state.get(source_key, "")
    st.session_state.proj_project_name = new_val
    st.session_state.t1_project_name = new_val
    st.session_state.t2_project_name = new_val
    st.session_state.t3_project_name = new_val

def format_client_display(name: str, honorific: str = "様") -> str:
    cleaned = name.strip() if name else ""
    if not cleaned:
        return ""
    if not honorific or honorific == "なし":
        return cleaned
    # すでに敬称が付いている場合は二重付与しない
    known_suffixes = ["様", "さん", "御中", "殿", "先生", "くん", "君", "ちゃん"]
    for sfx in known_suffixes:
        if cleaned.endswith(sfx):
            return cleaned
    return f"{cleaned} {honorific}"

def format_project_name_for_message(name: str) -> str:
    """
    管理用の案件名から、末尾（または先頭）に付与された日付コード（例: _20261202, _261202, -2026-12-02, _1202 等）を
    本文表示用に自動除去する。元の管理用案件名はそのまま保持される。
    """
    if not name:
        return ""
    cleaned = name.strip()
    # 末尾の8桁/6桁日付（例: _20261202, -2026-12-02, _261202, 半角/全角スペース+20261202）
    cleaned = re.sub(
        r'[\s_\-＿－]+(?:20\d{2}[_\-/]?(?:0[1-9]|1[0-2])[_\-/]?(?:0[1-9]|[12]\d|3[01])|\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$',
        '',
        cleaned
    )
    # 末尾の区切り記号付き4桁月日（例: _1202, -1202）※「イベント 2026」のようなスペース+西暦は誤除去しない
    cleaned = re.sub(
        r'[_\-＿－]+(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])$',
        '',
        cleaned
    )
    # 先頭の8桁日付プレフィックス（例: 20261202_15秒TVCM）
    cleaned = re.sub(
        r'^(?:20\d{2}[_\-/]?(?:0[1-9]|1[0-2])[_\-/]?(?:0[1-9]|[12]\d|3[01]))[\s_\-＿－]+',
        '',
        cleaned
    )
    return cleaned.strip() if cleaned.strip() else name.strip()

# ==========================================
# 依頼メッセージからのスマート自動解析エンジン
# ==========================================
def _parse_date_from_fragment(frag: str, today: datetime.date) -> datetime.date | None:
    """行・フレーズから日付（絶対日付・相対日付・曜日指定）を抽出"""
    if not frag:
        return None
    # 1. 明示的な日付（例: 2026/12/8, 2026年12月8日, 12/8, 12月8日）※2桁を先にマッチさせる
    m_date = re.search(
        r'(?<!\d)(?:(20\d{2})[年/\-])?\s*(1[0-2]|0?[1-9])(?:月|/)(3[01]|[12]\d|0?[1-9])日?(?!\d)',
        frag
    )
    if m_date:
        y = int(m_date.group(1)) if m_date.group(1) else today.year
        mo = int(m_date.group(2))
        da = int(m_date.group(3))
        try:
            d = datetime.date(y, mo, da)
            # 年省略で半年以上過去なら翌年扱い（例: 12月下旬に「1/5」と書かれた場合）
            if not m_date.group(1) and (today - d).days > 180:
                d = datetime.date(y + 1, mo, da)
            return d
        except Exception:
            pass

    # 2. 相対日付（本日・今日・明日・あす・明後日・あさって）
    if any(k in frag for k in ["明々後日", "しあさって"]):
        return today + datetime.timedelta(days=3)
    if any(k in frag for k in ["明後日", "あさって"]):
        return today + datetime.timedelta(days=2)
    if any(k in frag for k in ["明日", "あす", "あした", "翌日"]):
        return today + datetime.timedelta(days=1)
    if any(k in frag for k in ["本日", "今日", "きょう", "当日"]):
        return today

    # 3. 曜日指定（例: 来週月曜、今週金曜、水曜まで）
    wd_map = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}
    m_wd = re.search(r'(来週|今週)?(?:の)?([月火水木金土日])曜', frag)
    if m_wd:
        target_wd = wd_map[m_wd.group(2)]
        diff = (target_wd - today.weekday()) % 7
        if m_wd.group(1) == "来週":
            # 次の週の該当曜日
            days_until_next_mon = 7 - today.weekday()
            return today + datetime.timedelta(days=days_until_next_mon + target_wd)
        if diff == 0 and m_wd.group(1) != "今週":
            diff = 7
        return today + datetime.timedelta(days=diff)

    return None

def _strip_date_tokens(frag: str) -> str:
    """日付表現・ラベル部分を除去して時間帯テキストだけを残す"""
    s = frag
    # ラベル除去（例: データ渡し→, 納期： など）
    s = re.sub(
        r'^.*?(?:データお?渡し|素材お?渡し|データ搬入|素材搬入|データ共有|素材共有|データ送付|素材送付|データ入稿|素材入稿|搬入日?|入稿日?|お渡し|希望納期|ご希望納期|納期|納品日?|完パケ|戻し|上がり|初稿|締切|締め切り|〆切|作業予定日?|作業日)\s*(?:は|が|を|について)?\s*[：:→➔⇒\-－~〜]?\s*',
        '',
        s
    )
    # 絶対日付 + 曜日括弧（例: 2026/12/8（火）, 12月8日(火)）
    s = re.sub(
        r'(?:20\d{2}[年/\-])?\s*(?:1[0-2]|0?[1-9])(?:月|/)(?:3[01]|[12]\d|0?[1-9])日?\s*(?:[（(][月火水木金土日]曜?[）)])?',
        ' ',
        s
    )
    # 相対日付・曜日
    s = re.sub(r'(?:明々後日|しあさって|明後日|あさって|明日|あす|あした|翌日|本日|今日|きょう|当日|来週の?|今週の?|[月火水木金土日]曜日?)', ' ', s)
    return s.strip()

def _extract_delivery_time(frag: str) -> tuple[str, str]:
    """
    納期フレーズから (mode, value) を返す。
    mode: "calendar_time" | "tbd" | "none"
    """
    if not frag:
        return ("none", "")
    # 未定・要相談系
    if any(k in frag for k in ["未定", "未確定", "追って", "確認中"]):
        return ("tbd", "未定（確定次第ご相談）")
    if any(k in frag for k in ["要相談", "相談させて", "ご相談"]):
        return ("tbd", "要相談")

    rem = _strip_date_tokens(frag)

    # 具体的な時刻（例: 18時まで, 18:00, 夜21:00ごろ, 23:59まで）
    m_clock = re.search(
        r'(早朝|朝|午前|昼|午後|夕方|夜|深夜)?\s*(\d{1,2})\s*(?::|時)\s*(\d{2})?(?:分)?\s*(まで|ごろ|頃|前後|くらい|ぐらい|メド|目処|希望)?',
        rem
    )
    if m_clock:
        prefix = m_clock.group(1) or ""
        hr = int(m_clock.group(2))
        mn = int(m_clock.group(3)) if m_clock.group(3) else 0
        suffix = m_clock.group(4) or ""
        if hr == 18 and mn == 0 and suffix in ["", "まで", "希望"] and not prefix:
            return ("calendar_time", "18:00まで")
        if ((hr == 23 and mn == 59) or (hr == 24 and mn == 0)) and not prefix:
            return ("calendar_time", "23:59まで")
        end_sfx = suffix if suffix in ["まで", "ごろ", "頃", "前後", "くらい", "ぐらい"] else "まで"
        return ("calendar_time", f"{prefix}{hr:02d}:{mn:02d}{end_sfx}")

    # 時間帯キーワード
    if any(k in rem for k in ["午前中", "午前", "AM", "am"]):
        return ("calendar_time", "午前中")
    if "夕方" in rem:
        return ("calendar_time", "夕方まで")
    if "終日" in rem or re.search(r'(?:^|[\s、。])中(?:まで)?(?:$|[\s、。!！])', rem) or re.search(r'(?:[)）日]|本日|今日|明日|あす|明後日|あさって)\s*中(?:まで)?(?:$|[\s、。!！])', frag):
        return ("calendar_time", "中（終日）")
    if "日中" in rem:
        return ("calendar_time", "日中")
    if "深夜" in rem:
        return ("calendar_time", "深夜まで")
    if "夜" in rem:
        return ("calendar_time", "夜まで")

    return ("none", "")

def _extract_handover_time(frag: str) -> tuple[str, str]:
    """
    データ搬入フレーズから (mode, value) を返す。
    mode: "received" | "tbd" | "calendar_time" | "none"
    """
    if not frag:
        return ("none", "")
    # 受領済み判定（過去形・完了形）
    if any(k in frag for k in ["お送りしました", "送付しました", "送りました", "共有しました", "アップしました", "アップロードしました", "添付しました", "送付済み", "共有済み", "受領済み", "搬入済み"]):
        return ("received", "素材受領済み")
    # 未定・要相談判定
    if any(k in frag for k in ["未定", "未確定", "追って", "確認中"]):
        return ("tbd", "未定（確定次第ご連絡ください）")
    if any(k in frag for k in ["要相談", "相談させて", "ご相談"]):
        return ("tbd", "要相談")

    rem = _strip_date_tokens(frag)
    # 具体的な時刻表現をそのまま綺麗に抽出（例: 夜21:00ごろ, 15時頃, 夕方17:30前後）
    m_clock = re.search(
        r'((?:早朝|朝|午前|昼|午後|夕方|夜|深夜)\s*\d{1,2}\s*(?::|時)\s*(?:\d{2})?(?:分)?\s*(?:ごろ|頃|前後|くらい|ぐらい|まで|以降|予定)?|\d{1,2}\s*(?::|時)\s*(?:\d{2})?(?:分)?\s*(?:ごろ|頃|前後|くらい|ぐらい|まで|以降|予定)?)',
        rem
    )
    if m_clock:
        val = re.sub(r'\s+', '', m_clock.group(1)).strip()
        return ("calendar_time", val)

    # 時間帯キーワード（例: 夕方ごろ, 午前中, 夜）
    m_period = re.search(r'(午前中|午前|昼ごろ|昼頃|昼|午後|夕方ごろ|夕方頃|夕方|夜ごろ|夜頃|夜|深夜|終日|日中)', rem)
    if m_period:
        return ("calendar_time", m_period.group(1))

    return ("none", "")

def _infer_work_time_from_handover(han_time_str: str) -> str:
    """搬入時間帯から適切な作業時間帯（WORK_TIME_OPTIONS）を推測"""
    if not han_time_str:
        return "夜"
    if "深夜" in han_time_str:
        return "深夜"
    if "夜" in han_time_str:
        return "夜"
    m_hr = re.search(r'(\d{1,2})\s*(?::|時)', han_time_str)
    if m_hr:
        hr = int(m_hr.group(1))
        if hr >= 23:
            return "深夜"
        if hr >= 19:
            return "夜"
        if hr >= 15:
            return "夕方以降"
        if hr >= 12:
            return "午後"
        return "午後"
    if "夕方" in han_time_str:
        return "夕方以降"
    if "午前" in han_time_str or "朝" in han_time_str:
        return "午後"
    return "夜"

def parse_inquiry_message(text: str, today: datetime.date | None = None) -> dict:
    """
    クライアントからのメール・相談メッセージから
    案件情報（会社/氏名、案件名、ジャンル、尺/本数、搬入日、納期、作業予定日、作業内容、初回/リピート等）を高精度に抽出
    """
    if today is None:
        today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date()

    res = {
        "client_name": "",
        "honorific": "様",
        "project_name": "",
        "duration": None,
        "cm_count": None,
        "genre": "YouTube・配信",
        "delivery_mode": None,     # "calendar" | "tbd" | None
        "delivery_date": None,
        "delivery_time": "",
        "delivery_tbd": "",
        "handover_mode": None,     # "calendar" | "received" | "tbd" | None
        "handover_date": None,
        "handover_time": "",
        "handover_tbd": "",
        "work_mode": None,         # "calendar" | "tbd" | None
        "work_date": None,
        "work_time": "",
        "work_tbd": "",
        "greeting_type": GREETING_OPTIONS[0],
        "task_noise": True,
        "task_volume": True,
        "task_bgm": True,
        "task_master": True,
        "custom_tasks": [],
        "audio_spec": "平均ラウドネス値 -24.0 LKFS (TP -1.0dBTP以下)"
    }
    if not text or not text.strip():
        return res

    cleaned_text = text.strip()
    lines = [l.strip() for l in cleaned_text.splitlines() if l.strip()]

    # 1. 初回 / リピート判定
    is_new = False
    new_keywords = ["はじめまして", "初めまして", "初めてご連絡", "初めてご相談", "初めての依頼", "新規の案件", "お初にお目にかかります", "お声がけいただき"]
    repeat_keywords = ["いつもお世話", "いつも大変お世話", "前回の", "引き続き", "先日の", "リピート", "今回も"]
    for kw in new_keywords:
        if kw in cleaned_text:
            is_new = True
            break
    if not is_new:
        for kw in repeat_keywords:
            if kw in cleaned_text:
                is_new = False
                break
    res["greeting_type"] = GREETING_OPTIONS[1] if is_new else GREETING_OPTIONS[0]

    # 2. クライアント名（名乗り抽出：文中の「〜ですが」「〜でしょうか」誤爆を防止）
    client_name = ""
    non_name_words = [
        "お願い", "ご連絡", "相談", "見積", "お伺い", "問い合わせ", "依頼", "恐縮", "スケジュール",
        "都合", "タイト", "納期", "データ", "素材", "案件", "動画", "番組", "可能", "希望",
        "予定", "未定", "程度", "前後", "ありがとう", "よろしく", "大丈夫", "問題", "確認",
        "承知", "連絡", "急ぎ", "至急", "ほど", "くらい", "ぐらい", "ごろ", "頃", "CM", "MA",
        "午前中", "日中", "調整中", "制作中", "終日"
    ]
    for line in lines[:8]:
        c_line = re.sub(r'^(?:いつも|大変|お世話になっております|お世話になります|初めまして|はじめまして|[、。！？!\s])+', '', line)
        # 「〜と申します」または文末の「〜です。/！/改行」（「ですが」「でしょうか」「ですので」を除外）
        m = re.search(
            r'(?:([^\s,、。]*(?:株式会社|合同会社|有限会社|プロダクション|制作|スタジオ|事務所)[^\s,、。]*|[^\s,、。]{2,15})の)?\s*([^\s,、。]{1,10})(?:と申します|です(?=[。！!\s]|$))',
            c_line
        )
        if m:
            comp = m.group(1).strip() if m.group(1) else ""
            p_name = m.group(2).strip()
            if (
                not any(ng in p_name for ng in non_name_words)
                and not any(ng in comp for ng in ["スケジュール", "データ", "素材", "納期", "お願い", "都合"])
                and not any(p_name.endswith(sfx) for sfx in ["様", "さん", "殿", "ごろ", "頃", "まで", "分", "秒", "本"])
                and not re.search(r'\d', p_name)
            ):
                client_name = f"{comp} {p_name}" if comp else p_name
                break
    res["client_name"] = client_name

    # 3. ジャンル（案件名や尺の解釈より先に判定すると精度が高い）
    if any(k in cleaned_text for k in ["ドラマ", "映画", "自主映画", "シネマ", "短編"]):
        res["genre"] = "ドラマ・自主映画"
    elif re.search(r'(?:TVCM|WebCM|CM|コマーシャル|15秒|30秒)', cleaned_text, re.IGNORECASE):
        res["genre"] = "CM（15秒・30秒）"
    elif any(k in cleaned_text for k in ["番組", "テレビ", "TV", "バラエティ", "特番"]):
        res["genre"] = "番組"
    else:
        res["genre"] = "YouTube・配信"

    # 4. 案件名
    proj_name = ""
    ignore_brackets = {"急募", "至急", "ご相談", "相談", "ご依頼", "依頼", "お見積り", "お見積もり", "見積", "重要", "確認", "連絡"}
    for m_b in re.finditer(r'[「『【]([^」』】\n]{2,35})[」』】]', cleaned_text):
        cand_b = m_b.group(1).strip()
        if cand_b not in ignore_brackets:
            proj_name = cand_b
            break
    if not proj_name:
        # 「CM（15秒）」「15秒TVCM」「新商品紹介の30秒CM動画」「〇〇対談動画」など
        m_cm = re.search(
            r'([^\s,、。]{0,20}(?:(?:15|30|60)秒\s*)?(?:TV|Web|WEB|ラジオ)?CM(?:[（(][^）)\n]{1,12}[）)])?(?:動画)?)',
            cleaned_text
        )
        if m_cm and m_cm.group(1).strip():
            proj_name = m_cm.group(1).strip()
        else:
            m_word = re.search(
                r'([^\s,、。]{2,25}(?:対談動画|動画|番組|ラジオ|インタビュー|YouTube|PV|ボイスドラマ|ナレーション))',
                cleaned_text
            )
            if m_word:
                proj_name = m_word.group(1).strip()
            else:
                m_of = re.search(
                    r'([^\s,、。]{2,25}?)(?:の|について|に関する)?\s*(?:MA(?:作業|編集)?|音声編集|整音|ミックス)',
                    cleaned_text,
                    re.IGNORECASE
                )
                if m_of:
                    cand = m_of.group(1).strip()
                    if cand not in ["BGM", "SE", "効果音", "音源", "素材"]:
                        proj_name = cand
    res["project_name"] = proj_name

    # 5. 本数（CM等） & 尺・分数（時刻 21:00 を尺と誤認しないよう厳密化）
    m_cnt = re.search(r'(?:計|合計)?\s*(\d{1,2})\s*本', cleaned_text)
    if m_cnt:
        res["cm_count"] = max(1, int(m_cnt.group(1)))

    # スケジュール行を除いた本文から尺を抽出
    sched_kw_any = (
        "データ渡し", "データお渡し", "素材渡し", "素材お渡し", "データ搬入", "素材搬入", "搬入",
        "入稿", "データ共有", "素材共有", "データ送付", "素材送付", "納期", "納品", "締切", "〆切", "作業予定", "作業日"
    )
    non_sched_text = "\n".join([l for l in lines if not any(k in l for k in sched_kw_any)])

    m_hour_min = re.search(r'(\d+)\s*(?:時間|hr)\s*(\d+)?\s*(?:分|min)?', non_sched_text, re.IGNORECASE)
    m_min = re.search(r'(?:約|想定|尺)?\s*(\d+(?:\.\d+)?)\s*(?:分|min(?:utes?)?)(?:程度|前後|尺|間)?', non_sched_text, re.IGNORECASE)
    m_tc3 = re.search(r'(\d{1,2}):(\d{2}):(\d{2})', non_sched_text)
    m_tc2 = re.search(r'(?:尺|長さ|時間|TC|タイムコード)[：:はが\s]*(\d{1,2}):(\d{2})', non_sched_text)

    if m_hour_min:
        h = int(m_hour_min.group(1))
        m = int(m_hour_min.group(2)) if m_hour_min.group(2) else 0
        res["duration"] = float(h * 60 + m)
    elif m_min:
        res["duration"] = float(m_min.group(1))
    elif m_tc3:
        res["duration"] = round(int(m_tc3.group(1)) * 60 + int(m_tc3.group(2)) + int(m_tc3.group(3)) / 60.0, 1)
    elif m_tc2:
        res["duration"] = round(int(m_tc2.group(1)) + int(m_tc2.group(2)) / 60.0, 1)
    elif res["genre"] != "CM（15秒・30秒）":
        m_sec = re.search(r'(\d+)\s*秒', non_sched_text)
        if m_sec:
            res["duration"] = max(0.5, round(int(m_sec.group(1)) / 60.0, 1))

    # 6. スケジュール解析（データご搬入・ご希望納期・作業予定日を行ベースで正確に分離）
    handover_kws = [
        "データ渡し", "データお渡し", "素材渡し", "素材お渡し", "データ搬入", "素材搬入", "搬入",
        "データ共有", "素材共有", "データ送付", "素材送付", "データ入稿", "素材入稿", "入稿",
        "素材アップ", "データアップ", "ギガファイル", "お渡し"
    ]
    delivery_kws = [
        "希望納期", "ご希望納期", "納期", "納品", "完パケ", "戻し", "上がり", "初稿",
        "締切", "締め切り", "〆切", "デッドライン", "までにお願い", "までに欲し"
    ]
    work_kws = ["作業予定", "作業日", "MA日", "編集日"]

    # 1行に「搬入：〇〇、納期：〇〇」のように両方書かれている場合は分割して解析（※日付の半角スラッシュ / は分割しない）
    segments = []
    for l in lines:
        has_h = any(k in l for k in handover_kws)
        has_d = any(k in l for k in delivery_kws)
        if has_h and has_d:
            parts = re.split(r'[、,／]|(?<!\d)/(?!\d)', l)
            segments.extend([p.strip() for p in parts if p.strip()])
        else:
            segments.append(l)

    for seg in segments:
        is_h = any(k in seg for k in handover_kws)
        is_d = any(k in seg for k in delivery_kws)
        is_w = any(k in seg for k in work_kws)

        if is_h and not is_d:
            h_tmode, h_tval = _extract_handover_time(seg)
            h_date = _parse_date_from_fragment(seg, today)
            if h_tmode == "received":
                res["handover_mode"] = "received"
            elif h_tmode == "tbd" and h_date is None:
                res["handover_mode"] = "tbd"
                res["handover_tbd"] = h_tval
            elif h_date is not None:
                res["handover_mode"] = "calendar"
                res["handover_date"] = h_date
                if h_tmode == "calendar_time" and h_tval:
                    res["handover_time"] = h_tval

        elif is_d:
            d_tmode, d_tval = _extract_delivery_time(seg)
            d_date = _parse_date_from_fragment(seg, today)
            if d_tmode == "tbd" and d_date is None:
                res["delivery_mode"] = "tbd"
                res["delivery_tbd"] = d_tval
            elif d_date is not None:
                res["delivery_mode"] = "calendar"
                res["delivery_date"] = d_date
                if d_tmode == "calendar_time" and d_tval:
                    res["delivery_time"] = d_tval
                else:
                    res["delivery_time"] = "中（終日）"

        elif is_w:
            w_date = _parse_date_from_fragment(seg, today)
            if any(k in seg for k in ["未定", "要相談"]) and w_date is None:
                res["work_mode"] = "tbd"
                res["work_tbd"] = "要相談" if "要相談" in seg else "未定（搬入日確定後に決定）"
            elif w_date is not None:
                res["work_mode"] = "calendar"
                res["work_date"] = w_date
                _, w_tval = _extract_handover_time(seg)
                res["work_time"] = w_tval if w_tval in WORK_TIME_OPTIONS else _infer_work_time_from_handover(w_tval)

    # フォールバック：明示的な納期キーワードが無かった場合のみ、非搬入行から日付・時刻を探索
    if res["delivery_mode"] is None:
        for seg in segments:
            if any(k in seg for k in handover_kws) or any(k in seg for k in work_kws):
                continue
            d_fb = _parse_date_from_fragment(seg, today)
            if d_fb is not None:
                res["delivery_mode"] = "calendar"
                res["delivery_date"] = d_fb
                d_tmode, d_tval = _extract_delivery_time(seg)
                res["delivery_time"] = d_tval if (d_tmode == "calendar_time" and d_tval) else "中（終日）"
                break

    # 作業予定日のスマート推測（明示指定がない場合、搬入日・納期から整合性の取れた日付を自動セット）
    if res["work_mode"] is None:
        if res["handover_mode"] == "tbd" or res["delivery_mode"] == "tbd":
            res["work_mode"] = "tbd"
            res["work_tbd"] = "データご搬入後に調整"
        elif res["handover_mode"] == "calendar" and res["handover_date"] is not None:
            w_d = res["handover_date"]
            if res["delivery_date"] is not None and w_d > res["delivery_date"]:
                w_d = res["delivery_date"]
            res["work_mode"] = "calendar"
            res["work_date"] = w_d
            res["work_time"] = _infer_work_time_from_handover(res["handover_time"])
        elif res["handover_mode"] == "received":
            res["work_mode"] = "calendar"
            res["work_date"] = today
            res["work_time"] = "夜"
        elif res["delivery_mode"] == "calendar" and res["delivery_date"] is not None:
            # 納期のみ判明している場合、納期より後にならないよう調整
            if res["delivery_date"] <= today:
                res["work_mode"] = "calendar"
                res["work_date"] = res["delivery_date"]
                res["work_time"] = "終日"
            elif res["delivery_date"] == today + datetime.timedelta(days=1):
                res["work_mode"] = "calendar"
                res["work_date"] = today
                res["work_time"] = "夜"

    # 7. 作業内容の検出
    res["task_noise"] = any(k in cleaned_text for k in ["ノイズ", "リップ", "空調", "部屋鳴り", "ヒス", "雑音", "整音", "クリック"])
    res["task_volume"] = any(k in cleaned_text for k in ["音量", "音圧", "バランス", "レベル", "ラウドネス", "聞き取り", "EQ", "コンプ"])
    res["task_bgm"] = any(k in cleaned_text for k in ["BGM", "SE", "効果音", "音楽", "ダッキング", "サントラ"])
    res["task_master"] = any(k in cleaned_text for k in ["マスタリング", "書き出し", "WAV", "納品データ", "48k"])
    if not any([res["task_noise"], res["task_volume"], res["task_bgm"], res["task_master"]]):
        res["task_noise"] = True
        res["task_volume"] = True
        res["task_bgm"] = True
        res["task_master"] = True

    # 8. 音声仕様（ラウドネス規準）
    if "-14" in cleaned_text:
        res["audio_spec"] = "目標ラウドネス値 -14.0 LKFS (TP -1.0dBTP以下)"
    elif "-16" in cleaned_text:
        res["audio_spec"] = "目標ラウドネス値 -16.0 LKFS (TP -1.0dBTP以下)"
    else:
        res["audio_spec"] = "平均ラウドネス値 -24.0 LKFS (TP -1.0dBTP以下)"

    # 9. 特記事項・カスタム作業内容
    custom_lines = []
    if "フォーリー" in cleaned_text or "足音" in cleaned_text:
        custom_lines.append("フォーリー音・動作音の作成")
    if "ステム" in cleaned_text or "パラ" in cleaned_text:
        custom_lines.append("パラデータ（ステム音源）の書き出し")
    if "テロップ" in cleaned_text or "カット" in cleaned_text:
        custom_lines.append("テロップ・カット点に合わせた効果音配置")
    res["custom_tasks"] = custom_lines

    return res

def apply_parsed_inquiry_to_session(parsed: dict):
    """解析結果を各セッションステートに一括適用（ウィジェット描画前のスクリプト冒頭で呼ぶこと）"""
    summary_parts = []

    # クライアント名 & 敬称
    if parsed.get("client_name"):
        c_name = parsed["client_name"]
        st.session_state.proj_client_name = c_name
        st.session_state.t1_client_name = c_name
        st.session_state.t2_client_name = c_name
        st.session_state.t3_client_name = c_name
        summary_parts.append(f"宛名: **{c_name}**")

    # 案件名
    if parsed.get("project_name"):
        p_name = parsed["project_name"]
        st.session_state.proj_project_name = p_name
        st.session_state.t1_project_name = p_name
        st.session_state.t2_project_name = p_name
        st.session_state.t3_project_name = p_name
        summary_parts.append(f"案件名: **{p_name}**")

    # 挨拶タイプ
    if parsed.get("greeting_type"):
        g_type = parsed["greeting_type"]
        st.session_state.proj_greeting_type = g_type
        st.session_state.t1_greeting_choice = g_type
        st.session_state.t2_greeting_choice = g_type
        st.session_state.t3_greeting_choice = g_type
        st.session_state.sb_greeting_choice = g_type

    # ジャンル・尺・本数
    genre = parsed.get("genre", "YouTube・配信")
    dur = parsed.get("duration")
    cm_count = parsed.get("cm_count")
    first_id = 1
    if "quote_items" in st.session_state and st.session_state.quote_items:
        first_item = st.session_state.quote_items[0]
        first_id = first_item["id"]
        first_item["genre"] = genre
        st.session_state[f"genre_{first_id}"] = genre
        if dur is not None:
            first_item["duration"] = dur
            st.session_state[f"dur_{first_id}"] = dur
        if genre == "CM（15秒・30秒）":
            cnt_val = cm_count if cm_count is not None else 1
            first_item["cm_count"] = cnt_val
            st.session_state[f"cm_cnt_{first_id}"] = cnt_val
            summary_parts.append(f"ジャンル: **CM（{cnt_val}本）**")
        else:
            if dur is not None:
                summary_parts.append(f"ジャンル: **{genre}（{dur:g}分）**")
            else:
                summary_parts.append(f"ジャンル: **{genre}**")

    # 作業内容
    st.session_state.chk_inc_work_contents = True
    st.session_state.chk_task1 = parsed.get("task_noise", True)
    st.session_state.chk_task2 = parsed.get("task_volume", True)
    st.session_state.chk_task3 = parsed.get("task_bgm", True)
    st.session_state.chk_task4 = parsed.get("task_master", True)

    customs = parsed.get("custom_tasks", [])
    if customs:
        st.session_state.txt_custom_task = "\n".join(customs)

    # 音声仕様
    if parsed.get("audio_spec"):
        st.session_state.quote_audio_spec = parsed["audio_spec"]

    # スケジュール対象キー（単体・共通・1本目アイテムすべて同期）
    sched_item_keys = ["single", "common", f"item_{first_id}"]
    has_any_sched = any([
        parsed.get("delivery_mode"),
        parsed.get("handover_mode"),
        parsed.get("work_mode")
    ])
    if has_any_sched and len(st.session_state.get("quote_items", [])) == 1:
        st.session_state.quote_sched_mode = "📅 カレンダーから設定（おすすめ）"

    # 1) 希望納期
    d_mode = parsed.get("delivery_mode")
    if d_mode == "calendar" and parsed.get("delivery_date"):
        d_val = parsed["delivery_date"]
        t_val = parsed.get("delivery_time") or "中（終日）"
        for ik in sched_item_keys:
            st.session_state[f"d_mode_{ik}"] = "📅 カレンダー"
            st.session_state[f"d_date_{ik}"] = d_val
            if t_val in TIME_OPTIONS:
                st.session_state[f"d_time_{ik}"] = t_val
            else:
                st.session_state[f"d_time_{ik}"] = "✏️ 直接入力"
                st.session_state[f"d_custom_{ik}"] = t_val
        st.session_state["s_chk_del"] = True
        st.session_state["m_chk_del"] = True
        summary_parts.append(f"納期: **{format_date_jp(d_val)} {t_val}**")
    elif d_mode == "tbd":
        tbd_val = parsed.get("delivery_tbd") or "要相談"
        for ik in sched_item_keys:
            st.session_state[f"d_mode_{ik}"] = "❓ 未定・要相談"
            st.session_state[f"d_tbd_{ik}"] = tbd_val
        st.session_state["s_chk_del"] = True
        st.session_state["m_chk_del"] = True
        summary_parts.append(f"納期: **{tbd_val}**")

    # 2) データご搬入
    h_mode = parsed.get("handover_mode")
    if h_mode == "calendar" and parsed.get("handover_date"):
        h_val = parsed["handover_date"]
        ht_val = parsed.get("handover_time") or ""
        for ik in sched_item_keys:
            st.session_state[f"h_mode_{ik}"] = "📅 カレンダー"
            st.session_state[f"h_date_{ik}"] = h_val
            st.session_state[f"h_time_{ik}"] = ht_val
        st.session_state["s_chk_han"] = True
        st.session_state["m_chk_han"] = True
        summary_parts.append(f"搬入: **{format_date_jp(h_val)} {ht_val}**".strip())
    elif h_mode == "received":
        for ik in sched_item_keys:
            st.session_state[f"h_mode_{ik}"] = "✅ 受領済み"
            st.session_state[f"h_rcv_sel_{ik}"] = "素材受領済み"
        st.session_state["s_chk_han"] = True
        st.session_state["m_chk_han"] = True
        summary_parts.append("搬入: **素材受領済み**")
    elif h_mode == "tbd":
        htbd_val = parsed.get("handover_tbd") or "未定（確定次第ご連絡ください）"
        for ik in sched_item_keys:
            st.session_state[f"h_mode_{ik}"] = "❓ 未定・要相談"
            st.session_state[f"h_tbd_{ik}"] = htbd_val
        st.session_state["s_chk_han"] = True
        st.session_state["m_chk_han"] = True
        summary_parts.append(f"搬入: **{htbd_val}**")

    # 3) 作業予定日
    w_mode = parsed.get("work_mode")
    if w_mode == "calendar" and parsed.get("work_date"):
        w_val = parsed["work_date"]
        wt_val = parsed.get("work_time") or "夜"
        for ik in sched_item_keys:
            st.session_state[f"w_mode_{ik}"] = "📅 カレンダー"
            st.session_state[f"work_day_ids_{ik}"] = [1]
            st.session_state[f"w_date_{ik}_1"] = w_val
            if wt_val in WORK_TIME_OPTIONS:
                st.session_state[f"w_time_{ik}_1"] = wt_val
            else:
                st.session_state[f"w_time_{ik}_1"] = "✏️ 直接入力"
                st.session_state[f"w_custom_{ik}_1"] = wt_val
        st.session_state["s_chk_wrk"] = True
        st.session_state["m_chk_wrk"] = True
        summary_parts.append(f"作業予定: **{format_date_jp(w_val)} {wt_val}**")
    elif w_mode == "tbd":
        wtbd_val = parsed.get("work_tbd") or "データご搬入後に調整"
        for ik in sched_item_keys:
            st.session_state[f"w_mode_{ik}"] = "❓ 未定・要相談"
            st.session_state[f"w_tbd_{ik}"] = wtbd_val
        st.session_state["s_chk_wrk"] = True
        st.session_state["m_chk_wrk"] = True
        summary_parts.append(f"作業予定: **{wtbd_val}**")

    st.session_state["last_parse_summary"] = " ／ ".join(summary_parts)

def clear_quote_widget_keys():
    keys_to_delete = [
        k for k in list(st.session_state.keys())
        if any(k.startswith(prefix) for prefix in [
            "genre_", "dur_", "step_", "cond_", "custom_h_",
            "cm_pat_", "cm_price_", "cm_cnt_", "cm_cond_", "cm_adj_custom_",
            "fixed_sel_", "fn_", "fp_", "fc_", "wh_",
            "sched_del_", "sched_han_", "sched_rec_",
            "d_mode_", "d_tbd_", "d_free_", "d_date_", "d_time_", "d_custom_",
            "h_mode_", "h_tbd_", "h_free_", "h_rcv_", "h_rcv_sel_", "h_rcv_custom_", "h_date_", "h_time_",
            "w_mode_", "w_tbd_", "w_free_", "w_date_", "w_time_", "w_custom_", "del_w_", "work_day_ids_", "next_work_day_id_",
            "s_chk_", "m_chk_", "f_chk_", "free_delivery_input", "free_handover_input", "free_work_input",
            "quote_tax_option", "quote_sched_mode", "quote_sched_disp_style", "quote_sched_res_type", "quote_inc_delay_note",
            "chk_inc_work_contents", "chk_task1", "chk_task2", "chk_task3", "chk_task4", "txt_custom_task",
            "quote_audio_spec", "quote_inc_lufs14", "quote_inc_raw_note", "quote_audio_fmt",
            "quote_retake_choice", "custom_retake_policy", "quote_inc_rework_note",
            "sig_choice_t1", "sig_comm", "sig_eval",
            "t1_sig_choice", "t2_sig_choice", "t3_sig_choice", "sb_sig_choice",
            "override_flag_", "override_val_", "quote_overall_adj"
        ])
    ]
    for k in keys_to_delete:
        del st.session_state[k]

def load_project_into_session(project: dict):
    clear_quote_widget_keys()

    st.session_state.active_project_id = project["id"]
    st.session_state.proj_client_name = project.get("client_name", "")
    st.session_state.proj_orig_client_name = project.get("client_name", "").strip()
    st.session_state.proj_client_honorific = project.get("client_honorific", "様")
    st.session_state.proj_project_name = project.get("project_name", "")
    st.session_state.proj_status = project.get("status", "📝 お見積り中")
    st.session_state.proj_memo = project.get("memo", "")

    st.session_state.t1_client_name = st.session_state.proj_client_name
    st.session_state.t1_client_honorific = st.session_state.proj_client_honorific
    st.session_state.t1_project_name = st.session_state.proj_project_name

    st.session_state.t2_client_name = st.session_state.proj_client_name
    st.session_state.t2_client_honorific = st.session_state.proj_client_honorific
    st.session_state.t2_project_name = st.session_state.proj_project_name

    st.session_state.t3_client_name = st.session_state.proj_client_name
    st.session_state.t3_client_honorific = st.session_state.proj_client_honorific
    st.session_state.t3_project_name = st.session_state.proj_project_name

    # 1. 見積もりアイテム復元
    if "quote_items" in project and project["quote_items"]:
        st.session_state.quote_items = project["quote_items"]
        max_id = max([it.get("id", 1) for it in project["quote_items"]], default=1)
        st.session_state.next_item_id = max_id + 1

        for it in project["quote_items"]:
            iid = it.get("id", 1)
            st.session_state[f"genre_{iid}"] = it.get("genre", "番組")
            if "duration" in it:
                st.session_state[f"dur_{iid}"] = float(it["duration"])
            if "condition" in it:
                st.session_state[f"cond_{iid}"] = it["condition"]
            if "cm_pattern" in it:
                st.session_state[f"cm_pat_{iid}"] = it["cm_pattern"]
            if "cm_unit_price" in it:
                st.session_state[f"cm_price_{iid}"] = int(it["cm_unit_price"])
            if "cm_count" in it:
                st.session_state[f"cm_cnt_{iid}"] = int(it["cm_count"])
            if "cm_condition" in it:
                st.session_state[f"cm_cond_{iid}"] = it["cm_condition"]
            if "cm_custom_adj" in it:
                st.session_state[f"cm_adj_custom_{iid}"] = int(it["cm_custom_adj"])
            if "fixed_choice" in it:
                st.session_state[f"fixed_sel_{iid}"] = it["fixed_choice"]
            if "fixed_name" in it:
                st.session_state[f"fn_{iid}"] = it["fixed_name"]
            if "fixed_price" in it:
                st.session_state[f"fp_{iid}"] = int(it["fixed_price"])
            if "fixed_count" in it:
                st.session_state[f"fc_{iid}"] = int(it["fixed_count"])
            if "work_hours" in it:
                st.session_state[f"wh_{iid}"] = float(it["work_hours"])
            if "manual_price_enabled" in it:
                st.session_state[f"override_flag_{iid}"] = bool(it["manual_price_enabled"])
            if "manual_price" in it:
                st.session_state[f"override_val_{iid}"] = int(it["manual_price"])

    # 2. 見積もり詳細設定（税・スケジュール・仕様・修正規定・署名等）の復元
    qs = project.get("quote_settings", {})
    if qs:
        if "tax_option" in qs:
            st.session_state.quote_tax_option = qs["tax_option"]
        if "schedule_mode" in qs:
            st.session_state.quote_sched_mode = qs["schedule_mode"]
        if "sched_display_style" in qs:
            st.session_state.quote_sched_disp_style = qs["sched_display_style"]
        if "schedule_reservation_type" in qs:
            st.session_state.quote_sched_res_type = qs["schedule_reservation_type"]
        if "include_delay_note" in qs:
            st.session_state.quote_inc_delay_note = qs["include_delay_note"]

        for k in ["use_delivery", "use_handover", "use_work"]:
            if k in qs:
                short_k = k.replace("use_", "")
                for pfx in ["s_chk_", "m_chk_", "f_chk_"]:
                    st.session_state[f"{pfx}{short_k}"] = qs[k]

        if "free_delivery_input" in qs:
            st.session_state.free_delivery_input = qs["free_delivery_input"]
        if "free_handover_input" in qs:
            st.session_state.free_handover_input = qs["free_handover_input"]
        if "free_work_input" in qs:
            st.session_state.free_work_input = qs["free_work_input"]

        sched_items = qs.get("schedule_items_data", {})
        for sk, sval in sched_items.items():
            if any(sk.startswith(dp) for dp in ["d_date_", "h_date_", "w_date_"]):
                try:
                    st.session_state[sk] = datetime.date.fromisoformat(sval)
                except Exception:
                    pass
            else:
                st.session_state[sk] = sval

        if "include_work_contents" in qs:
            st.session_state.chk_inc_work_contents = qs["include_work_contents"]
        for tk in ["c_task1", "c_task2", "c_task3", "c_task4"]:
            if tk in qs:
                st.session_state[tk.replace("c_", "chk_")] = qs[tk]
        if "c_custom_task" in qs:
            st.session_state.txt_custom_task = qs["c_custom_task"]

        if "audio_spec" in qs:
            st.session_state.quote_audio_spec = qs["audio_spec"].replace("LUFS", "LKFS")
        if "include_lufs14_note" in qs:
            st.session_state.quote_inc_lufs14 = qs["include_lufs14_note"]
        if "include_raw_audio_note" in qs:
            st.session_state.quote_inc_raw_note = qs["include_raw_audio_note"]
        if "audio_format" in qs:
            st.session_state.quote_audio_fmt = qs["audio_format"]

        if "retake_policy_choice" in qs:
            st.session_state.quote_retake_choice = qs["retake_policy_choice"]
        if "custom_retake" in qs:
            st.session_state.custom_retake_policy = qs["custom_retake"]
        if "include_rework_fee_note" in qs:
            st.session_state.quote_inc_rework_note = qs["include_rework_fee_note"]

        if "sig_choice_t1" in qs:
            st.session_state.sig_choice_t1 = qs["sig_choice_t1"]
        if "overall_adj_price" in qs:
            st.session_state.quote_overall_adj = int(qs["overall_adj_price"])
        if "overall_adj_note" in qs:
            st.session_state.quote_overall_adj_note = qs["overall_adj_note"]

    # 3. 連絡タブの復元
    comm_data = project.get("comm_data", {})
    st.session_state.comm_file_type = comm_data.get("file_type", "ミックスファイル")
    st.session_state.comm_pattern = comm_data.get("pattern", "🎵 ファイル送付（基本・シンプル）")
    st.session_state.comm_url = comm_data.get("url", "")
    st.session_state.comm_url_meta = comm_data.get("url_meta", "")
    st.session_state.comm_free_text = comm_data.get("free_text", "")
    st.session_state.comm_closing = comm_data.get("closing", "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。")
    if "sig_comm" in comm_data:
        st.session_state.sig_comm = comm_data["sig_comm"]

    # 4. 納品タブの復元
    eval_data = project.get("eval_data", {})
    st.session_state.eval_impression = eval_data.get("impression", "とてもスムーズ")
    st.session_state.eval_appeal_flag = eval_data.get("appeal_flag", True)
    if "sig_eval" in eval_data:
        st.session_state.sig_eval = eval_data["sig_eval"]

    # 5. 署名設定の全タブ復元
    saved_sig = project.get("signature_type") or qs.get("sig_choice_t1", comm_data.get("sig_comm", eval_data.get("sig_eval", "なし")))
    if saved_sig == "ココナラ・ランサーズ用":
        saved_sig = "ココナラ用"
    if saved_sig not in SIG_OPTIONS:
        saved_sig = "なし"
    st.session_state.proj_signature_type = saved_sig
    st.session_state.t1_sig_choice = saved_sig
    st.session_state.t2_sig_choice = saved_sig
    st.session_state.t3_sig_choice = saved_sig
    st.session_state.sb_sig_choice = saved_sig

    # 6. 挨拶タイプ設定の全タブ復元
    saved_greeting = project.get("greeting_type", GREETING_OPTIONS[0])
    if saved_greeting not in GREETING_OPTIONS:
        saved_greeting = GREETING_OPTIONS[1] if "初回" in str(saved_greeting) else GREETING_OPTIONS[0]
    st.session_state.proj_greeting_type = saved_greeting
    st.session_state.t1_greeting_choice = saved_greeting
    st.session_state.t2_greeting_choice = saved_greeting
    st.session_state.t3_greeting_choice = saved_greeting
    st.session_state.sb_greeting_choice = saved_greeting

def reset_to_new_project():
    clear_quote_widget_keys()

    st.session_state.active_project_id = "new"
    st.session_state.proj_client_name = ""
    st.session_state.proj_orig_client_name = ""
    st.session_state.proj_client_honorific = "様"
    st.session_state.proj_project_name = ""
    st.session_state.proj_status = "📝 お見積り中"
    st.session_state.proj_memo = ""

    st.session_state.t1_client_name = ""
    st.session_state.t1_client_honorific = "様"
    st.session_state.t1_project_name = ""

    st.session_state.t2_client_name = ""
    st.session_state.t2_client_honorific = "様"
    st.session_state.t2_project_name = ""

    st.session_state.t3_client_name = ""
    st.session_state.t3_client_honorific = "様"
    st.session_state.t3_project_name = ""

    st.session_state.quote_items = [{"id": 1, "genre": "番組", "duration": 15.0}]
    st.session_state.next_item_id = 2

    # 見積もり詳細設定のデフォルト
    st.session_state.quote_tax_option = "税込（内税表記）"
    st.session_state.quote_sched_mode = "📅 カレンダーから設定（おすすめ）"
    st.session_state.quote_sched_disp_style = "📋 案件ごとにまとめて表示（おすすめ）"
    st.session_state.quote_sched_res_type = "なし（記載しない）"
    st.session_state.quote_inc_delay_note = True
    st.session_state.chk_inc_work_contents = True
    st.session_state.chk_task1 = True
    st.session_state.chk_task2 = True
    st.session_state.chk_task3 = True
    st.session_state.chk_task4 = True
    st.session_state.txt_custom_task = ""
    st.session_state.quote_audio_spec = "平均ラウドネス値 -24.0 LKFS (TP -1.0dBTP以下)"
    st.session_state.quote_inc_lufs14 = False
    st.session_state.quote_inc_raw_note = False
    st.session_state.quote_audio_fmt = "WAV (48kHz / 24bit)"
    st.session_state.quote_retake_choice = "記載しない"
    st.session_state.custom_retake_policy = ""
    st.session_state.quote_inc_rework_note = False
    st.session_state.sig_choice_t1 = "なし"
    st.session_state.quote_overall_adj = 0
    st.session_state.quote_overall_adj_note = "端数調整・お値引き"

    # 連絡タブのデフォルト
    st.session_state.comm_file_type = "ミックスファイル"
    st.session_state.comm_pattern = "🎵 ファイル送付（基本・シンプル）"
    st.session_state.comm_url = ""
    st.session_state.comm_url_meta = ""
    st.session_state.comm_free_text = ""
    st.session_state.comm_closing = "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。"
    st.session_state.sig_comm = "なし"

    # 納品タブのデフォルト
    st.session_state.eval_impression = "とてもスムーズ"
    st.session_state.eval_appeal_flag = True
    st.session_state.sig_eval = "なし"

    # 署名選択の全タブ初期化
    st.session_state.proj_signature_type = "なし"
    st.session_state.t1_sig_choice = "なし"
    st.session_state.t2_sig_choice = "なし"
    st.session_state.t3_sig_choice = "なし"
    st.session_state.sb_sig_choice = "なし"

    # 挨拶タイプの全タブ初期化
    st.session_state.proj_greeting_type = GREETING_OPTIONS[0]
    st.session_state.t1_greeting_choice = GREETING_OPTIONS[0]
    st.session_state.t2_greeting_choice = GREETING_OPTIONS[0]
    st.session_state.t3_greeting_choice = GREETING_OPTIONS[0]
    st.session_state.sb_greeting_choice = GREETING_OPTIONS[0]

def save_current_project_data(force_as_new: bool = False, target_id: str = None) -> str:
    projects = load_projects()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # 最新のquote_items情報をセッションステートから同期
    updated_items = []
    for it in st.session_state.quote_items:
        iid = it["id"]
        genre = st.session_state.get(f"genre_{iid}", it.get("genre", "番組"))
        item_copy = {
            "id": iid,
            "genre": genre
        }
        if genre in ["YouTube・配信", "番組", "ドラマ・自主映画"]:
            item_copy["duration"] = st.session_state.get(f"dur_{iid}", it.get("duration", 15.0))
            item_copy["condition"] = st.session_state.get(f"cond_{iid}", "標準（収録状態良好: ±0h）")
        elif genre == "CM（15秒・30秒）":
            item_copy["cm_pattern"] = st.session_state.get(f"cm_pat_{iid}", "通常")
            item_copy["cm_unit_price"] = st.session_state.get(f"cm_price_{iid}", 3000)
            item_copy["cm_count"] = st.session_state.get(f"cm_cnt_{iid}", 1)
            item_copy["cm_condition"] = st.session_state.get(f"cm_cond_{iid}", "標準（追加補正なし: ±0円）")
            item_copy["cm_custom_adj"] = st.session_state.get(f"cm_adj_custom_{iid}", 0)
        elif genre == "固定単価・レギュラー番組":
            item_copy["fixed_choice"] = st.session_state.get(f"fixed_sel_{iid}", "")
            item_copy["fixed_name"] = st.session_state.get(f"fn_{iid}", "")
            item_copy["fixed_price"] = st.session_state.get(f"fp_{iid}", 3000)
            item_copy["fixed_count"] = st.session_state.get(f"fc_{iid}", 1)
        elif genre == "その他（作業時間計算）":
            item_copy["work_hours"] = st.session_state.get(f"wh_{iid}", 2.0)
        is_ov = st.session_state.get(f"override_flag_{iid}", it.get("manual_price_enabled", False))
        item_copy["manual_price_enabled"] = is_ov
        if is_ov:
            item_copy["manual_price"] = int(st.session_state.get(f"override_val_{iid}", it.get("manual_price", 0)))
        updated_items.append(item_copy)

    st.session_state.quote_items = updated_items

    client = st.session_state.get("proj_client_name", "").strip()
    proj_title = st.session_state.get("proj_project_name", "").strip()

    if client and proj_title:
        display_name = f"{client} - {proj_title}"
    elif client:
        display_name = f"{client}（案件名未定）"
    elif proj_title:
        display_name = f"{proj_title}"
    else:
        display_name = f"無題の案件（{now_str}）"

    status = st.session_state.get("proj_status", "📝 お見積り中")
    memo = st.session_state.get("proj_memo", "")

    # スケジュール個別データの収集
    schedule_items_data = {}
    for k, v in list(st.session_state.items()):
        if any(k.startswith(pfx) for pfx in [
            "d_mode_", "d_tbd_", "d_free_", "d_date_", "d_time_", "d_custom_",
            "h_mode_", "h_tbd_", "h_free_", "h_rcv_", "h_rcv_sel_", "h_rcv_custom_", "h_date_", "h_time_",
            "w_mode_", "w_tbd_", "w_free_", "w_date_", "w_time_", "w_custom_",
            "work_day_ids_", "next_work_day_id_"
        ]):
            if isinstance(v, (datetime.date, datetime.datetime)):
                schedule_items_data[k] = v.isoformat()
            else:
                schedule_items_data[k] = v

    quote_settings = {
        "tax_option": st.session_state.get("quote_tax_option", "税込（内税表記）"),
        "schedule_mode": st.session_state.get("quote_sched_mode", "📅 案件ごとに個別に設定（推奨）" if len(st.session_state.quote_items) > 1 else "📅 カレンダーから設定（おすすめ）"),
        "sched_display_style": st.session_state.get("quote_sched_disp_style", "📋 案件ごとにまとめて表示（おすすめ）"),
        "schedule_reservation_type": st.session_state.get("quote_sched_res_type", "なし（記載しない）"),
        "include_delay_note": st.session_state.get("quote_inc_delay_note", True),
        "use_delivery": st.session_state.get("s_chk_del", st.session_state.get("m_chk_del", st.session_state.get("f_chk_del", True))),
        "use_handover": st.session_state.get("s_chk_han", st.session_state.get("m_chk_han", st.session_state.get("f_chk_han", True))),
        "use_work": st.session_state.get("s_chk_wrk", st.session_state.get("m_chk_wrk", st.session_state.get("f_chk_wrk", True))),
        "free_delivery_input": st.session_state.get("free_delivery_input", ""),
        "free_handover_input": st.session_state.get("free_handover_input", ""),
        "free_work_input": st.session_state.get("free_work_input", ""),
        "schedule_items_data": schedule_items_data,
        "include_work_contents": st.session_state.get("chk_inc_work_contents", True),
        "c_task1": st.session_state.get("chk_task1", True),
        "c_task2": st.session_state.get("chk_task2", True),
        "c_task3": st.session_state.get("chk_task3", True),
        "c_task4": st.session_state.get("chk_task4", True),
        "c_custom_task": st.session_state.get("txt_custom_task", ""),
        "audio_spec": st.session_state.get("quote_audio_spec", "平均ラウドネス値 -24.0 LKFS (TP -1.0dBTP以下)"),
        "include_lufs14_note": st.session_state.get("quote_inc_lufs14", False),
        "include_raw_audio_note": st.session_state.get("quote_inc_raw_note", False),
        "audio_format": st.session_state.get("quote_audio_fmt", "WAV (48kHz / 24bit)"),
        "retake_policy_choice": st.session_state.get("quote_retake_choice", "記載しない"),
        "custom_retake": st.session_state.get("custom_retake_policy", ""),
        "include_rework_fee_note": st.session_state.get("quote_inc_rework_note", False),
        "sig_choice_t1": st.session_state.get("t1_sig_choice", st.session_state.get("proj_signature_type", "なし")),
        "overall_adj_price": int(st.session_state.get("quote_overall_adj", 0)),
        "overall_adj_note": st.session_state.get("quote_overall_adj_note", "端数調整・お値引き")
    }

    comm_data = {
        "file_type": st.session_state.get("comm_file_type", "ミックスファイル"),
        "pattern": st.session_state.get("comm_pattern", "🎵 ファイル送付（基本・シンプル）"),
        "url": st.session_state.get("comm_url", ""),
        "url_meta": st.session_state.get("comm_url_meta", ""),
        "free_text": st.session_state.get("comm_free_text", ""),
        "closing": st.session_state.get("comm_closing", ""),
        "sig_comm": st.session_state.get("t2_sig_choice", st.session_state.get("proj_signature_type", "なし"))
    }

    eval_data = {
        "impression": st.session_state.get("eval_impression", "とてもスムーズ"),
        "appeal_flag": st.session_state.get("eval_appeal_flag", True),
        "sig_eval": st.session_state.get("t3_sig_choice", st.session_state.get("proj_signature_type", "なし"))
    }

    client_honorific = st.session_state.get("proj_client_honorific", "様")
    signature_type = st.session_state.get("proj_signature_type", "なし")
    greeting_type = st.session_state.get("proj_greeting_type", GREETING_OPTIONS[0])
    current_id = target_id or st.session_state.get("active_project_id", "new")
    if force_as_new or current_id == "new":
        new_id = f"proj_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        project_record = {
            "id": new_id,
            "name": display_name,
            "client_name": client,
            "client_honorific": client_honorific,
            "signature_type": signature_type,
            "greeting_type": greeting_type,
            "project_name": proj_title,
            "status": status,
            "memo": memo,
            "created_at": now_str,
            "updated_at": now_str,
            "quote_items": st.session_state.quote_items,
            "quote_settings": quote_settings,
            "comm_data": comm_data,
            "eval_data": eval_data
        }
        projects.insert(0, project_record)
        st.session_state.active_project_id = new_id
        st.session_state.proj_orig_client_name = client
    else:
        found = False
        for p in projects:
            if p["id"] == current_id:
                p["name"] = display_name
                p["client_name"] = client
                p["client_honorific"] = client_honorific
                p["signature_type"] = signature_type
                p["greeting_type"] = greeting_type
                p["project_name"] = proj_title
                p["status"] = status
                p["memo"] = memo
                p["updated_at"] = now_str
                p["quote_items"] = st.session_state.quote_items
                p["quote_settings"] = quote_settings
                p["comm_data"] = comm_data
                p["eval_data"] = eval_data
                found = True
                break
        if not found:
            project_record = {
                "id": current_id,
                "name": display_name,
                "client_name": client,
                "client_honorific": client_honorific,
                "signature_type": signature_type,
                "greeting_type": greeting_type,
                "project_name": proj_title,
                "status": status,
                "memo": memo,
                "created_at": now_str,
                "updated_at": now_str,
                "quote_items": st.session_state.quote_items,
                "quote_settings": quote_settings,
                "comm_data": comm_data,
                "eval_data": eval_data
            }
            projects.insert(0, project_record)
        st.session_state.proj_orig_client_name = client

    save_projects(projects)

    # Googleドライブ自動バックアップ
    sync_cfg = load_sync_config()
    if sync_cfg.get("auto_sync", True):
        sync_dir = sync_cfg.get("sync_dir", "").strip()
        if sync_dir and os.path.exists(sync_dir):
            sync_backup_to_dir(sync_dir)

    return display_name

@st.dialog("💾 案件の保存確認")
def show_save_confirm_dialog(project_id: str):
    projects = load_projects()
    matched = [p for p in projects if p["id"] == project_id]
    orig_name = matched[0].get("name", "既存案件") if matched else "既存案件"
    curr_client = st.session_state.get("proj_client_name", "").strip()
    curr_proj = st.session_state.get("proj_project_name", "").strip()
    curr_display = f"{curr_client} - {curr_proj}" if (curr_client and curr_proj) else (curr_client or curr_proj or orig_name)

    st.markdown(f"""
    <div style="background: #F8FAFC; border: 1.5px solid #E2E8F0; border-radius: 8px; padding: 12px 16px; margin-bottom: 1rem;">
        <div style="font-size: 0.8rem; font-weight: 700; color: #64748B;">📁 保存対象の案件:</div>
        <div style="font-size: 1.05rem; font-weight: 700; color: #1E3A8A; margin-top: 2px;">{curr_display}</div>
        <div style="font-size: 0.78rem; color: #94A3B8; margin-top: 2px;">（元の登録名: {orig_name}）</div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("既存の案件データを**上書き更新**しますか？  \nそれとも別案件として**別名保存（新規追加）**しますか？")
    st.write("")

    col_dlg1, col_dlg2 = st.columns(2)
    with col_dlg1:
        if st.button("💾 上書き保存する", type="primary", use_container_width=True, key="dlg_btn_overwrite"):
            saved_title = save_current_project_data(force_as_new=False, target_id=project_id)
            st.toast(f"✅ 案件「{saved_title}」を上書き保存しました！", icon="💾")
            st.rerun()
    with col_dlg2:
        if st.button("✨ 別名で新規保存", use_container_width=True, key="dlg_btn_save_as_new"):
            saved_title = save_current_project_data(force_as_new=True)
            st.toast(f"✨ 別名（新規案件）として「{saved_title}」を保存しました！", icon="✨")
            st.rerun()

def handle_save_project():
    current_id = st.session_state.get("active_project_id", "new")
    current_client = st.session_state.get("proj_client_name", "").strip()
    orig_client = st.session_state.get("proj_orig_client_name", "").strip()

    # 1. 新規案件（まだID未発行）
    if current_id == "new":
        saved_title = save_current_project_data(force_as_new=True)
        st.toast(f"✅ 案件「{saved_title}」を新規保存しました！", icon="💾")
        st.rerun()

    # 2. 既存案件で、クライアント名が別のものが入った場合 -> 自動で別名保存！
    elif orig_client != current_client and current_client:
        saved_title = save_current_project_data(force_as_new=True)
        st.toast(f"📋 クライアント名が「{orig_client or '未設定'}」から「{current_client}」に変更されたため、別名（新規案件）として保存しました！", icon="✨")
        st.rerun()

    # 3. それ以外（既存案件でクライアント名が同じ、または未入力のままなど） -> 上書き確認ダイアログ
    else:
        show_save_confirm_dialog(current_id)

def delete_active_project():
    current_id = st.session_state.get("active_project_id", "new")
    if current_id != "new":
        projects = load_projects()
        projects = [p for p in projects if p["id"] != current_id]
        save_projects(projects)
        reset_to_new_project()

# ==========================================
# 複数案件（マルチアイテム）のセッション管理
# ==========================================
if "quote_items" not in st.session_state:
    st.session_state.quote_items = [
        {"id": 1, "genre": "番組", "duration": 15.0}
    ]
if "next_item_id" not in st.session_state:
    st.session_state.next_item_id = 2

def add_quote_item():
    st.session_state.quote_items.append({
        "id": st.session_state.next_item_id,
        "genre": "CM（15秒・30秒）",
        "duration": 15.0
    })
    st.session_state.next_item_id += 1

def remove_quote_item(item_id: int):
    if len(st.session_state.quote_items) > 1:
        st.session_state.quote_items = [it for it in st.session_state.quote_items if it["id"] != item_id]

# ==========================================
# スケジュール・作業日（複数日対応）ヘルパー
# ==========================================
TIME_OPTIONS = ["中（終日）", "夕方まで", "午前中", "23:59まで", "18:00まで", "要相談", "✏️ 直接入力"]
WORK_TIME_OPTIONS = ["夜", "夕方以降", "終日", "午前中", "午後", "深夜", "要相談", "✏️ 直接入力"]

def get_work_day_ids(item_key: str) -> list[int]:
    sess_key = f"work_day_ids_{item_key}"
    if sess_key not in st.session_state:
        st.session_state[sess_key] = [1]
    return st.session_state[sess_key]

def add_work_day(item_key: str):
    sess_key = f"work_day_ids_{item_key}"
    next_key = f"next_work_day_id_{item_key}"
    if sess_key not in st.session_state:
        st.session_state[sess_key] = [1]
    if next_key not in st.session_state:
        st.session_state[next_key] = 2
    st.session_state[sess_key].append(st.session_state[next_key])
    st.session_state[next_key] += 1

def remove_work_day(item_key: str, w_id: int):
    sess_key = f"work_day_ids_{item_key}"
    if sess_key in st.session_state and len(st.session_state[sess_key]) > 1:
        st.session_state[sess_key] = [x for x in st.session_state[sess_key] if x != w_id]
        st.session_state.pop(f"w_date_{item_key}_{w_id}", None)
        st.session_state.pop(f"w_time_{item_key}_{w_id}", None)
        st.session_state.pop(f"w_custom_{item_key}_{w_id}", None)

def render_schedule_inputs(
    item_key: str,
    item_title: str = "",
    default_del_days: int = 3,
    default_han_days: int = 1,
    default_work_days_offset: int = 1,
    show_title: bool = True
) -> dict:
    today = datetime.date.today()
    if show_title and item_title:
        st.markdown(f'<div style="font-weight: 700; color: #0F766E; font-size: 1.05rem; margin-bottom: 0.7rem; border-bottom: 1px solid #CCFBF1; padding-bottom: 0.3rem;">📌 {item_title}</div>', unsafe_allow_html=True)

    # 1. 希望納期（カレンダー / 未定・要相談 / 個別入力）
    st.markdown("🎯 **ご希望納期**")
    d_mode_key = f"d_mode_{item_key}"
    d_mode_opts = ["📅 カレンダー", "❓ 未定・要相談", "✏️ 個別入力"]
    if d_mode_key not in st.session_state or st.session_state[d_mode_key] not in d_mode_opts:
        st.session_state[d_mode_key] = d_mode_opts[0]
    d_mode = st.radio(
        "ご希望納期の入力方法",
        d_mode_opts,
        horizontal=True,
        label_visibility="collapsed",
        key=d_mode_key
    )

    if d_mode == "📅 カレンダー":
        col_d1, col_d2 = st.columns([3, 2])
        with col_d1:
            del_date = st.date_input("ご希望納期の日付", value=today + datetime.timedelta(days=default_del_days), key=f"d_date_{item_key}")
        with col_d2:
            del_time = st.selectbox("納期の時間帯", TIME_OPTIONS, key=f"d_time_{item_key}")

        if del_time == "✏️ 直接入力":
            del_custom = st.text_input("具体的な納期時間", value="18:00まで", key=f"d_custom_{item_key}")
            del_text = f"{format_date_jp(del_date)} {del_custom.strip()}"
        else:
            del_text = f"{format_date_jp(del_date)} {del_time}"
    elif d_mode == "❓ 未定・要相談":
        del_tbd_opts = [
            "未定（確定次第ご相談）",
            "要相談",
            "未定",
            "素材ご搬入後、2〜3日以内",
            "素材ご搬入後、1週間以内"
        ]
        del_text = st.selectbox("納期の表記を選択", del_tbd_opts, key=f"d_tbd_{item_key}")
    else:
        d_free_key = f"d_free_{item_key}"
        if d_free_key not in st.session_state:
            st.session_state[d_free_key] = "未定"
        del_text = st.text_input(
            "ご希望納期（個別入力）",
            placeholder="例：12月中旬ごろ / 要相談 / 素材受領後3営業日",
            key=d_free_key
        ).strip()

    # 2. データご搬入（カレンダー / 受領済み / 未定・要相談 / 個別入力）
    st.markdown("📦 **データご搬入**")
    h_mode_key = f"h_mode_{item_key}"
    h_mode_opts = ["📅 カレンダー", "✅ 受領済み", "❓ 未定・要相談", "✏️ 個別入力"]
    if h_mode_key not in st.session_state or st.session_state[h_mode_key] not in h_mode_opts:
        if st.session_state.get(f"h_rcv_{item_key}", False):
            st.session_state[h_mode_key] = "✅ 受領済み"
        else:
            st.session_state[h_mode_key] = h_mode_opts[0]
    h_mode = st.radio(
        "データご搬入の入力方法",
        h_mode_opts,
        horizontal=True,
        label_visibility="collapsed",
        key=h_mode_key
    )
    is_received = (h_mode == "✅ 受領済み")

    if h_mode == "✅ 受領済み":
        col_r1, col_r2 = st.columns([3, 2])
        with col_r1:
            rcv_status = st.selectbox(
                "受領ステータス表記",
                ["素材受領済み", "受領済み", "データ受領済み", "搬入済み", "素材受領済み（データ確認完了）", "✏️ 直接入力"],
                key=f"h_rcv_sel_{item_key}"
            )
        with col_r2:
            if rcv_status == "✏️ 直接入力":
                han_text = st.text_input("具体的な表記", value="素材受領済み", key=f"h_rcv_custom_{item_key}").strip()
            else:
                han_text = rcv_status
                st.caption(f"※メッセージには「・データご搬入： {han_text}」と記載されます。")
    elif h_mode == "📅 カレンダー":
        col_h1, col_h2 = st.columns([3, 2])
        with col_h1:
            han_date = st.date_input("データご搬入日", value=today + datetime.timedelta(days=default_han_days), key=f"h_date_{item_key}")
        with col_h2:
            han_time = st.text_input("搬入時間・メモ", value="21:30ごろ", key=f"h_time_{item_key}")
        han_text = f"{format_date_jp(han_date)} {han_time}".strip()
    elif h_mode == "❓ 未定・要相談":
        han_tbd_opts = [
            "未定（確定次第ご連絡ください）",
            "要相談",
            "未定",
            "ご準備でき次第"
        ]
        han_text = st.selectbox("搬入日の表記を選択", han_tbd_opts, key=f"h_tbd_{item_key}")
    else:
        h_free_key = f"h_free_{item_key}"
        if h_free_key not in st.session_state:
            st.session_state[h_free_key] = "未定"
        han_text = st.text_input(
            "データご搬入（個別入力）",
            placeholder="例：来週頭ごろ / 撮影終了後すぐ / 未定",
            key=h_free_key
        ).strip()

    # 3. 作業予定日（カレンダー（複数日対応） / 未定・要相談 / 個別入力）
    st.markdown("🛠️ **作業予定日**（大型案件や別日作業に対応）")
    w_mode_key = f"w_mode_{item_key}"
    w_mode_opts = ["📅 カレンダー", "❓ 未定・要相談", "✏️ 個別入力"]
    if w_mode_key not in st.session_state or st.session_state[w_mode_key] not in w_mode_opts:
        st.session_state[w_mode_key] = w_mode_opts[0]
    w_mode = st.radio(
        "作業予定日の入力方法",
        w_mode_opts,
        horizontal=True,
        label_visibility="collapsed",
        key=w_mode_key
    )

    if w_mode == "📅 カレンダー":
        w_ids = get_work_day_ids(item_key)
        work_parts = []

        for idx, w_id in enumerate(w_ids):
            day_num = idx + 1
            day_label = f"作業日（{day_num}日目）" if len(w_ids) > 1 else "作業予定日"

            if len(w_ids) > 1:
                c_w1, c_w2, c_w3 = st.columns([3, 2, 1])
            else:
                c_w1, c_w2 = st.columns([3, 2])
                c_w3 = None

            with c_w1:
                w_date = st.date_input(
                    day_label,
                    value=today + datetime.timedelta(days=default_work_days_offset + idx),
                    key=f"w_date_{item_key}_{w_id}"
                )
            with c_w2:
                def_t_idx = min(idx, len(WORK_TIME_OPTIONS) - 2)
                w_time = st.selectbox(
                    f"時間帯（{day_num}日目）" if len(w_ids) > 1 else "作業時間帯",
                    WORK_TIME_OPTIONS,
                    index=def_t_idx,
                    key=f"w_time_{item_key}_{w_id}"
                )
            if c_w3 is not None:
                with c_w3:
                    st.write("")
                    st.write("")
                    st.button("🗑️", key=f"del_w_{item_key}_{w_id}", help=f"{day_num}日目を削除", on_click=remove_work_day, args=(item_key, w_id))

            if w_time == "✏️ 直接入力":
                w_custom = st.text_input(f"具体的な作業時間（{day_num}日目）", value="夜", key=f"w_custom_{item_key}_{w_id}")
                work_parts.append(f"{format_date_jp(w_date)} {w_custom.strip()}")
            else:
                work_parts.append(f"{format_date_jp(w_date)} {w_time}")

        st.button(
            f"➕ 作業予定日を追加（{len(w_ids) + 1}日目）",
            key=f"add_w_btn_{item_key}",
            on_click=add_work_day,
            args=(item_key,)
        )

        work_text = "、".join(work_parts)
    elif w_mode == "❓ 未定・要相談":
        work_tbd_opts = [
            "データご搬入後に調整",
            "未定（搬入日確定後に決定）",
            "要相談",
            "未定"
        ]
        work_text = st.selectbox("作業予定日の表記を選択", work_tbd_opts, key=f"w_tbd_{item_key}")
    else:
        w_free_key = f"w_free_{item_key}"
        if w_free_key not in st.session_state:
            st.session_state[w_free_key] = "未定"
        work_text = st.text_input(
            "作業予定日（個別入力）",
            placeholder="例：ご搬入の翌日〜翌々日 / 12月中旬 / 未定",
            key=w_free_key
        ).strip()

    return {
        "title": item_title,
        "delivery": del_text,
        "handover": han_text,
        "work": work_text,
        "is_received": is_received
    }

# カスタムCSS
st.markdown("""
<style>
    /* メインタイトル（明るいグラデーション） */
    .main-header {
        font-size: 2.1rem;
        font-weight: 800;
        background: linear-gradient(135deg, #1E3A8A 0%, #2563EB 50%, #0D9488 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        letter-spacing: -0.5px;
        margin-bottom: 0.3rem;
    }
    .sub-header {
        font-size: 0.96rem;
        color: #475569;
        margin-bottom: 1.4rem;
        line-height: 1.6;
    }

    /* 各セクションのステップバッジ＆見出し */
    .section-title {
        font-size: 1.15rem;
        font-weight: 700;
        color: #0F172A;
        display: flex;
        align-items: center;
        margin-top: 1.2rem;
        margin-bottom: 0.8rem;
    }
    .step-badge {
        display: inline-flex;
        align-items: center;
        font-size: 0.75rem;
        font-weight: 800;
        padding: 3px 9px;
        border-radius: 6px;
        margin-right: 8px;
        letter-spacing: 0.5px;
    }
    .step-badge-blue {
        background-color: #DBEAFE;
        color: #1D4ED8;
    }
    .step-badge-teal {
        background-color: #CCFBF1;
        color: #0F766E;
    }
    .step-badge-purple {
        background-color: #F3E8FF;
        color: #7E22CE;
    }
    .step-badge-green {
        background-color: #DCFCE7;
        color: #15803D;
    }

    /* お見積もり結果カード（明るく視認性の高いスタイル） */
    .metric-card {
        background: linear-gradient(135deg, #F0FDF4 0%, #EFF6FF 100%);
        border: 2px solid #BFDBFE;
        border-radius: 16px;
        padding: 1.4rem;
        margin-bottom: 1.2rem;
        box-shadow: 0 4px 16px rgba(37, 99, 235, 0.08);
    }
    .total-price {
        font-size: 2.6rem;
        font-weight: 900;
        color: #1E40AF;
        letter-spacing: -0.5px;
        margin: 0.3rem 0;
    }
    .tax-note {
        font-size: 0.82rem;
        font-weight: 600;
        color: #047857;
        background: #DCFCE7;
        padding: 3px 10px;
        border-radius: 9999px;
        display: inline-block;
    }
    .breakdown-box {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 0.8rem 1rem;
        margin-top: 0.9rem;
    }
    .breakdown-title {
        font-size: 0.82rem;
        font-weight: 700;
        color: #64748B;
        margin-bottom: 0.4rem;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }
    .breakdown-item {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 0.4rem 0;
        border-bottom: 1px dashed #F1F5F9;
        font-size: 0.88rem;
        color: #1E293B;
    }
    .breakdown-item:last-child {
        border-bottom: none;
    }
    .breakdown-price {
        font-weight: 700;
        color: #2563EB;
        font-size: 0.95rem;
    }

    /* コピーツールチップ / 注意書き案内 */
    .copy-tip {
        background: #EFF6FF;
        border-left: 4px solid #3B82F6;
        padding: 0.65rem 1rem;
        border-radius: 8px;
        font-size: 0.88rem;
        color: #1E40AF;
        margin-bottom: 1rem;
        font-weight: 500;
        display: flex;
        align-items: center;
        gap: 6px;
    }

    /* タブデザイン */
    .stTabs [data-baseweb="tab-list"] {
        display: flex;
        flex-wrap: wrap !important;
        gap: 8px;
        background-color: #F8FAFC;
        padding: 6px;
        border-radius: 10px;
        border: 1px solid #E2E8F0;
    }
    .stTabs [data-baseweb="tab"] {
        padding: 9px 20px;
        font-size: 0.95rem;
        font-weight: 600;
        border-radius: 8px;
        color: #475569;
        transition: all 0.2s ease;
    }
    .stTabs [aria-selected="true"] {
        background-color: #FFFFFF !important;
        color: #2563EB !important;
        box-shadow: 0 2px 8px rgba(37, 99, 235, 0.12);
        font-weight: 700;
    }

    /* コードブロック・メッセージ表示枠の自動折り返し（枠からはみ出さない） */
    div[data-testid="stCodeBlock"], div[data-testid="stCode"], .stCodeBlock {
        max-width: 100% !important;
        overflow-x: hidden !important;
    }
    div[data-testid="stCodeBlock"] pre, div[data-testid="stCode"] pre, .stCodeBlock pre, pre {
        white-space: pre-wrap !important;
        word-break: break-word !important;
        overflow-wrap: break-word !important;
        font-size: 0.92rem !important;
        line-height: 1.68 !important;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Hiragino Kaku Gothic ProN", "Yu Gothic", sans-serif, 'Consolas', monospace !important;
        background-color: #F8FAFC !important;
        overflow-x: hidden !important;
    }
    div[data-testid="stCodeBlock"] code, div[data-testid="stCode"] code, .stCodeBlock code, code {
        white-space: pre-wrap !important;
        word-break: break-word !important;
        overflow-wrap: break-word !important;
        font-family: inherit !important;
    }

    /* プロジェクト・ステータスバッジ */
    .status-badge {
        display: inline-flex;
        align-items: center;
        font-size: 0.78rem;
        font-weight: 700;
        padding: 3px 10px;
        border-radius: 9999px;
        letter-spacing: 0.3px;
    }
    .status-estimate { background-color: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; }
    .status-working  { background-color: #FEF3C7; color: #B45309; border: 1px solid #FDE68A; }
    .status-retake   { background-color: #FFEDD5; color: #C2410C; border: 1px solid #FED7AA; }
    .status-delivery { background-color: #F3E8FF; color: #7E22CE; border: 1px solid #E9D5FF; }
    .status-done     { background-color: #DCFCE7; color: #15803D; border: 1px solid #BBF7D0; }
</style>
""", unsafe_allow_html=True)


# ==========================================
# 計算ロジック
# ==========================================
def calc_duration_price(minutes: float, is_drama: bool = False) -> tuple[int, float]:
    """
    YouTube・配信 / 番組 / ドラマ・自主映画 の補間計算を行う関数
    戻り値: (基本金額, 想定作業時間)
    """
    factor = 2 if is_drama else 1

    if minutes <= 5:
        base_price = 6000 * factor
    elif minutes <= 15:
        rate = 300 * factor
        base = 6000 * factor
        diff = minutes - 5
        base_price = int(round(base + diff * rate))
    elif minutes <= 30:
        rate = 200 * factor
        base = 9000 * factor
        diff = minutes - 15
        base_price = int(round(base + diff * rate))
    elif minutes <= 60:
        rate = 400 * factor
        base = 12000 * factor
        diff = minutes - 30
        base_price = int(round(base + diff * rate))
    else:
        rate = 400 * factor
        base = 24000 * factor
        diff = minutes - 60
        base_price = int(round(base + diff * rate))

    base_hours = round(base_price / 3000.0, 1)
    return base_price, base_hours


# ==========================================
# 依頼文からのスマート解析結果が保留されている場合、UI描画前にセッションに一括反映
# ==========================================
if st.session_state.pop("pending_clear_inquiry", False):
    st.session_state["raw_inquiry_textarea"] = ""
    st.session_state.pop("last_parse_summary", None)

if "pending_inquiry_parsed" in st.session_state:
    _pending_parsed = st.session_state.pop("pending_inquiry_parsed")
    apply_parsed_inquiry_to_session(_pending_parsed)

if st.session_state.pop("show_parse_toast", False):
    st.toast("✨ 依頼文から各項目を自動入力しました！", icon="✨")

# ==========================================
# サイドバー: 案件（プロジェクト）管理
# ==========================================
with st.sidebar:
    st.markdown('<div style="font-size: 1.25rem; font-weight: 800; color: #1E3A8A; margin-bottom: 0.8rem;">📁 案件・プロジェクト管理</div>', unsafe_allow_html=True)

    all_projects = load_projects()
    project_options = ["＋ 新規案件を作成"] + [f"{p.get('status', '').split(' ')[0]} {p.get('name', '無題')}" for p in all_projects]

    current_active_id = st.session_state.get("active_project_id", "new")
    current_idx = 0
    if current_active_id != "new":
        for i, p in enumerate(all_projects):
            if p["id"] == current_active_id:
                current_idx = i + 1
                break

    def on_project_selected():
        selected = st.session_state.sidebar_project_select
        if selected == "＋ 新規案件を作成":
            reset_to_new_project()
        else:
            idx = project_options.index(selected) - 1
            if 0 <= idx < len(all_projects):
                load_project_into_session(all_projects[idx])

    st.selectbox(
        "作業する案件を選択",
        project_options,
        index=current_idx if current_idx < len(project_options) else 0,
        key="sidebar_project_select",
        on_change=on_project_selected
    )

    st.markdown("---")

    st.markdown('<div style="font-weight: 700; font-size: 0.95rem; color: #334155; margin-bottom: 0.4rem;">⚙️ 案件基本情報</div>', unsafe_allow_html=True)
    c_name_disp = st.session_state.get('proj_client_name', '').strip() or '（未入力）'
    p_name_disp = st.session_state.get('proj_project_name', '').strip() or '（未入力）'
    st.caption(f"👤 クライアント: **{c_name_disp}**  \n🎬 案件名: **{p_name_disp}**")

    status_list = [
        "📝 お見積り中",
        "🎧 制作中（初稿前）",
        "🔄 修正対応中",
        "📦 納品・検収中",
        "✅ 取引完了"
    ]
    cur_status = st.session_state.get("proj_status", "📝 お見積り中")
    status_idx = status_list.index(cur_status) if cur_status in status_list else 0

    st.selectbox(
        "進捗ステータス",
        status_list,
        index=status_idx,
        key="proj_status"
    )

    cur_greet_sb = st.session_state.get("sb_greeting_choice", st.session_state.get("proj_greeting_type", GREETING_OPTIONS[0]))
    greet_sb_idx = GREETING_OPTIONS.index(cur_greet_sb) if cur_greet_sb in GREETING_OPTIONS else 0
    st.selectbox(
        "🤝 お取引関係（挨拶の選択）",
        GREETING_OPTIONS,
        index=greet_sb_idx,
        key="sb_greeting_choice",
        on_change=sync_greeting_type,
        args=("sb_greeting_choice",),
        help="「初回・新規」を選ぶと、見積もりや制作中の挨拶が『はじめまして/お声がけ御礼』に自動で切り替わります"
    )

    cur_sig_p = st.session_state.get("sb_sig_choice", st.session_state.get("proj_signature_type", "なし"))
    sig_p_idx = SIG_OPTIONS.index(cur_sig_p) if cur_sig_p in SIG_OPTIONS else 0
    st.selectbox(
        "🖋️ 署名の選択（案件基本）",
        SIG_OPTIONS,
        index=sig_p_idx,
        key="sb_sig_choice",
        on_change=sync_signature_type,
        args=("sb_sig_choice",),
        help="この案件で使用する署名を選択できます（各タブの画面でもワンクリックで切り替え可能）"
    )

    st.text_area(
        "案件メモ・備忘録（任意）",
        value=st.session_state.get("proj_memo", ""),
        height=90,
        key="proj_memo"
    )

    col_sb1, col_sb2 = st.columns([1, 1])
    with col_sb1:
        if st.button("💾 案件を保存", type="primary", use_container_width=True, key="btn_save_proj"):
            handle_save_project()

    with col_sb2:
        if current_active_id != "new":
            if st.button("🗑️ 案件を削除", use_container_width=True, key="btn_del_proj"):
                delete_active_project()
                st.toast("🗑️ 案件を削除しました。", icon="🗑️")
                st.rerun()

    st.markdown("---")

    with st.expander("☁️ デバイス間・Googleドライブ自動同期", expanded=True):
        gas_url = get_gas_url()
        active_sync_dir = get_active_sync_dir()

        if gas_url:
            st.markdown(
                """
                <div style="background: #F0FDF4; border: 1px solid #86EFAC; border-radius: 8px; padding: 10px; margin-bottom: 0.75rem;">
                    <div style="font-weight: 700; color: #166534; font-size: 0.88rem; display: flex; align-items: center; gap: 6px;">
                        <span>🟢</span><span>Web常時同期が有効です（全デバイス・ブラウザ対応）</span>
                    </div>
                    <div style="font-size: 0.78rem; color: #15803D; margin-top: 4px; line-height: 1.45;">
                        どのPC（Windows/Mac）・スマートフォン・タブレットからブラウザで開いても、Googleドライブから最新の案件・設定データが自動同期されます。<br>
                        <b>手動のバックアップ・復元操作は不要です。</b>
                    </div>
                </div>
                """,
                unsafe_allow_html=True
            )
            col_g1, col_g2 = st.columns(2)
            with col_g1:
                if st.button("🔄 今すぐ同期", use_container_width=True, key="btn_sync_gas"):
                    with st.spinner("Googleドライブと同期中..."):
                        ok, msg = sync_all_with_gas()
                    if ok:
                        st.toast("✅ Googleドライブと同期完了しました！", icon="☁️")
                        st.rerun()
                    else:
                        st.error(msg)
            with col_g2:
                if st.button("📂 クラウドから再読込", use_container_width=True, key="btn_reload_gas"):
                    with st.spinner("最新データを取得中..."):
                        cloud_p = fetch_from_gas("projects")
                        if cloud_p and isinstance(cloud_p, list):
                            save_projects(cloud_p)
                            st.session_state._gas_projects_fetched = True
                            st.toast("✅ 最新データを再読込しました！", icon="📂")
                            st.rerun()
                        else:
                            st.error("クラウドデータの取得に失敗しました。")
        elif active_sync_dir:
            st.markdown(
                f"""
                <div style="background: #F0FDF4; border: 1px solid #86EFAC; border-radius: 8px; padding: 10px; margin-bottom: 0.75rem;">
                    <div style="font-weight: 700; color: #166534; font-size: 0.88rem; display: flex; align-items: center; gap: 6px;">
                        <span>🟢</span><span>PCローカルGoogleドライブ連携中</span>
                    </div>
                    <div style="font-size: 0.78rem; color: #15803D; margin-top: 4px; line-height: 1.45;">
                        このPCのGoogleドライブフォルダと自動同期しています。<br>
                        ※スマホや他PCのWeb版でも同期したい場合は、下の「🌐 Web常時同期（GAS連携）」を設定してください。
                    </div>
                    <div style="font-size: 0.72rem; color: #4B5563; margin-top: 6px; word-break: break-all;">
                        📁 同期先: <code>{active_sync_dir}</code>
                    </div>
                </div>
                """,
                unsafe_allow_html=True
            )
            col_g1, col_g2 = st.columns(2)
            with col_g1:
                if st.button("🔄 今すぐ再同期", use_container_width=True, key="btn_sync_save"):
                    ok, msg = sync_backup_to_dir(active_sync_dir)
                    if ok:
                        st.toast("✅ Googleドライブと同期完了しました！", icon="☁️")
                    else:
                        st.error(msg)
            with col_g2:
                if st.button("📂 クラウドから再読込", use_container_width=True, key="btn_sync_load"):
                    ok, msg = restore_from_sync_dir(active_sync_dir)
                    if ok:
                        st.toast("✅ Googleドライブから最新データを再読込しました！", icon="📂")
                        st.rerun()
                    else:
                        st.error(msg)
        else:
            st.markdown(
                """
                <div style="font-size: 0.78rem; color: #1E3A8A; background: #EFF6FF; padding: 8px 12px; border-radius: 6px; margin-bottom: 0.75rem; border: 1px solid #BFDBFE;">
                    💡 <b>どのデバイス（スマホ・PC・タブレット）でも過去案件を自動共有</b><br>
                    下の「🌐 Web常時同期（GAS連携）」を設定すると、手動バックアップ不要で常に全端末で最新データが同期されます。
                </div>
                """,
                unsafe_allow_html=True
            )

        with st.expander("🌐 Web常時同期（Google Apps Script連携）の設定", expanded=not bool(gas_url)):
            st.markdown(
                '<div style="font-size: 0.78rem; color: #475569; margin-bottom: 0.5rem;">'
                'Google Drive内に作成したGAS（Google Apps Script）のWebアプリURLを入力すると、'
                'Streamlit Cloud上の全デバイスからGoogleドライブの案件・署名データを完全自動同期できます。'
                '</div>',
                unsafe_allow_html=True
            )
            cur_gas_val = gas_url
            input_gas_val = st.text_input(
                "GAS Webアプリ URL",
                value=cur_gas_val,
                type="password" if cur_gas_val else "default",
                help="https://script.google.com/macros/s/.../exec 形式のURL",
                key="input_gas_url_field"
            )
            col_gas_b1, col_gas_b2 = st.columns(2)
            with col_gas_b1:
                if st.button("💾 URLを保存", use_container_width=True, key="btn_save_gas_url"):
                    clean_url = input_gas_val.strip()
                    save_sync_config({"gas_url": clean_url})
                    st.session_state.gas_url_custom = clean_url
                    st.toast("✅ GAS URLを保存しました！", icon="💾")
                    st.rerun()
            with col_gas_b2:
                if st.button("🔌 接続テスト", use_container_width=True, key="btn_test_gas"):
                    test_url = input_gas_val.strip() or gas_url
                    if not test_url:
                        st.error("URLを入力してください。")
                    else:
                        try:
                            with st.spinner("通信テスト中..."):
                                resp = requests.get(test_url, params={"type": "projects"}, timeout=8)
                            if resp.status_code == 200:
                                st.success("✅ 接続成功！Googleドライブと通信できました。")
                            else:
                                st.error(f"HTTPステータス: {resp.status_code}")
                        except Exception as te:
                            st.error(f"接続失敗: {te}")

            with st.expander("📖 3分でできるGAS Webアプリの設定手順"):
                st.markdown(
                    """
                    1. [Google Drive](https://drive.google.com/) を開く
                    2. 左上の「**＋ 新規**」→「**その他**」→「**Google Apps Script**」をクリック
                    3. エディタに表示されたコードをすべて消し、下のコードを貼り付ける
                    4. 右上の「**デプロイ**」→「**新しいデプロイ**」をクリック
                    5. 種類の選択で「**ウェブアプリ**」を選択
                       - **次のユーザーとして実行**: 自分
                       - **アクセスできるユーザー**: 全員（Anyone）
                    6. 「**デプロイ**」をクリックし、承認を許可する
                    7. 発行された「**ウェブアプリのURL**」をコピーして上の入力欄に貼り付けて保存！
                    """
                )
                gas_code_snippet = """// ==========================================
// 見積もりアシスタント Google Drive 同期API
// ==========================================
function getTargetFolder() {
  var parentName = "KO SUTUDIO_仕事用";
  var subName = "見積もりアシスタント";
  var parents = DriveApp.getFoldersByName(parentName);
  var parent = parents.hasNext() ? parents.next() : DriveApp.createFolder(parentName);
  var subs = parent.getFoldersByName(subName);
  return subs.hasNext() ? subs.next() : parent.createFolder(subName);
}

function getFileName(type) {
  if (type === "signatures") return "signatures_data.json";
  if (type === "programs") return "custom_programs.json";
  return "projects_data.json";
}

function doGet(e) {
  var type = (e && e.parameter && e.parameter.type) ? e.parameter.type : "projects";
  var folder = getTargetFolder();
  var fileName = getFileName(type);
  var files = folder.getFilesByName(fileName);
  var content = "[]";
  if (type === "signatures") content = "{}";
  if (files.hasNext()) {
    content = files.next().getBlob().getDataAsString("UTF-8");
  }
  return ContentService.createTextOutput(content).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  var type = (e && e.parameter && e.parameter.type) ? e.parameter.type : "projects";
  var content = (e && e.postData && e.postData.contents) ? e.postData.contents : "";
  if (!content) {
    return ContentService.createTextOutput(JSON.stringify({status: "error", message: "Empty body"})).setMimeType(ContentService.MimeType.JSON);
  }
  var folder = getTargetFolder();
  var fileName = getFileName(type);
  var files = folder.getFilesByName(fileName);
  if (files.hasNext()) {
    files.next().setContent(content);
  } else {
    folder.createFile(fileName, content, "application/json");
  }
  // 案件データの場合は日別バックアップも自動作成
  if (type === "projects") {
    var todayStr = Utilities.formatDate(new Date(), "Asia/Tokyo", "yyyyMMdd");
    var backupName = "backup_projects_" + todayStr + ".json";
    var bfiles = folder.getFilesByName(backupName);
    if (bfiles.hasNext()) {
      bfiles.next().setContent(content);
    } else {
      folder.createFile(backupName, content, "application/json");
    }
  }
  return ContentService.createTextOutput(JSON.stringify({status: "ok"})).setMimeType(ContentService.MimeType.JSON);
}"""
                st.code(gas_code_snippet, language="javascript")

        with st.expander("📁 PCローカル同期先フォルダの設定"):
            sync_cfg = load_sync_config()
            cur_sync_dir = sync_cfg.get("sync_dir", DEFAULT_SYNC_DIR)
            auto_sync_val = sync_cfg.get("auto_sync", True)

            input_sync_dir = st.text_input(
                "同期先フォルダパス（PC実行時）",
                value=cur_sync_dir,
                help="Google Drive for Desktop のマイドライブ内フォルダなどを指定できます",
                key="input_sync_dir"
            )
            ch_auto_sync = st.checkbox("案件保存時にローカルGoogleドライブにも同期", value=auto_sync_val, key="chk_auto_sync")
            if input_sync_dir != cur_sync_dir or ch_auto_sync != auto_sync_val:
                save_sync_config({"sync_dir": input_sync_dir, "auto_sync": ch_auto_sync})

        with st.expander("📥 手動バックアップ (JSONファイル保存・復元)"):
            st.markdown('<div style="font-size: 0.78rem; color: #64748B; margin-bottom: 0.5rem;">万が一の予備用として、JSONファイルを直接ダウンロード・アップロードできます。</div>', unsafe_allow_html=True)
            all_proj_json = json.dumps(load_projects(), ensure_ascii=False, indent=2)
            st.download_button(
                label="📥 案件データを保存 (JSON)",
                data=all_proj_json,
                file_name=f"ma_assistant_projects_{datetime.date.today().strftime('%Y%m%d')}.json",
                mime="application/json",
                use_container_width=True,
                key="dl_backup_btn"
            )
            uploaded_backup = st.file_uploader("📤 JSONバックアップを復元", type=["json"], key="upload_backup")
            if uploaded_backup is not None:
                if st.button("復元を実行", key="btn_restore"):
                    try:
                        restore_data = json.load(uploaded_backup)
                        if isinstance(restore_data, list):
                            save_projects(restore_data)
                            st.success("✅ データを復元しました！")
                            st.rerun()
                    except Exception as e:
                        st.error(f"復元エラー: {e}")

    with st.expander("🖋️ 署名の事前登録・編集"):
        st.markdown('<div style="font-size: 0.82rem; color: #64748B; margin-bottom: 0.5rem;">登録した署名は、各メッセージの末尾でワンクリックで使い分けできます。</div>', unsafe_allow_html=True)
        cur_sigs = load_signatures()
        sig_coco_val = st.text_area(
            "ココナラ用（クリエイター名・屋号等）",
            value=cur_sigs.get("coconala", ""),
            height=70,
            key="sig_coco_val"
        )
        sig_lanc_val = st.text_area(
            "ランサーズ用（クリエイター名・屋号等）",
            value=cur_sigs.get("lancers", ""),
            height=70,
            key="sig_lanc_val"
        )
        sig_real_val = st.text_area(
            "本名・ビジネス用（氏名・肩書・メール等）",
            value=cur_sigs.get("realname", ""),
            height=80,
            key="sig_real_val"
        )
        if st.button("💾 署名設定を保存", key="btn_save_sig_sb", use_container_width=True):
            save_signatures({
                "coconala": sig_coco_val.strip(),
                "lancers": sig_lanc_val.strip(),
                "realname": sig_real_val.strip()
            })
            st.toast("✅ 署名を保存しました！", icon="🖋️")
            st.rerun()


# ==========================================
# アプリケーションヘッダー & アクティブ案件バー
# ==========================================
st.markdown('<div class="main-header">🎙️ 音声編集（MA）業務アシスタント</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-header">見積もり計算から制作中のファイル送信・やり取りメッセージ、納品後の評価コメントまでをワンストップで作成します。</div>', unsafe_allow_html=True)

# アクティブ案件情報バー
active_name = st.session_state.get("proj_client_name", "").strip()
active_proj = st.session_state.get("proj_project_name", "").strip()
active_status = st.session_state.get("proj_status", "📝 お見積り中")

if active_name and active_proj:
    current_proj_label = f"{active_name} ｜ {active_proj}"
elif active_name:
    current_proj_label = f"{active_name}（案件名未定）"
elif active_proj:
    current_proj_label = f"{active_proj}"
else:
    current_proj_label = "＋ 新規案件（未保存）"

status_class = "status-estimate"
if "🎧" in active_status:
    status_class = "status-working"
elif "🔄" in active_status:
    status_class = "status-retake"
elif "📦" in active_status:
    status_class = "status-delivery"
elif "✅" in active_status:
    status_class = "status-done"

col_bar1, col_bar2 = st.columns([5, 1])
with col_bar1:
    bar_html = (
        f'<div style="background: #F8FAFC; border: 1.5px solid #E2E8F0; border-radius: 10px; padding: 8px 16px; display: flex; align-items: center; gap: 10px; margin-bottom: 0.6rem;">'
        f'<span style="font-size: 0.82rem; font-weight: 800; color: #475569; letter-spacing: 0.5px;">📁 進行中の案件:</span>'
        f'<span style="font-size: 0.98rem; font-weight: 700; color: #1E3A8A;">{current_proj_label}</span>'
        f'<span class="status-badge {status_class}">{active_status}</span>'
        f'</div>'
    )
    st.markdown(bar_html, unsafe_allow_html=True)
with col_bar2:
    if st.button("💾 案件を保存", key="btn_quick_save", type="primary", use_container_width=True):
        handle_save_project()

# 3つのタブを作成
tab1, tab2, tab3 = st.tabs([
    "💰 見積もり・提案作成",
    "✉️ 連絡・ファイル送信",
    "💬 納品・評価コメント作成"
])


# ==========================================
# タブ1: 見積もり作成
# ==========================================
with tab1:
    col_input, col_result = st.columns([1, 1], gap="large")

    with col_input:
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-blue">STEP 1</span>
            <span>案件情報・依頼内容の入力</span>
        </div>
        """, unsafe_allow_html=True)

        # 依頼メッセージからの一括自動入力（スマート解析）
        with st.expander("📥 依頼文・相談メッセージから一括自動入力（スマート解析）", expanded=bool(st.session_state.get("last_parse_summary"))):
            st.markdown(
                '<div style="font-size: 0.82rem; color: #475569; margin-bottom: 0.5rem; line-height: 1.5;">'
                'クライアントから届いたメールやチャット文をそのまま貼り付けると、'
                '<b>会社/氏名・案件名・ジャンル/尺/本数・データ搬入日・希望納期・作業予定日・作業内容・初回/リピート</b>を自動解析して各入力欄へ一発セットします。'
                '</div>',
                unsafe_allow_html=True
            )
            raw_msg_input = st.text_area(
                "相談・依頼メッセージを貼り付け",
                height=115,
                placeholder="例：\nCM（15秒）MAをお願いしたいのですが、スケジュールのご都合はいかがでしょうか？\n\nデータ渡し→本日 夜21:00ごろ\n納期→あす12/8（火）中\n\nタイトなスケジュールで恐縮ですが、よろしくお願いします。",
                key="raw_inquiry_textarea"
            )
            col_parse_btn1, col_parse_btn2 = st.columns([1, 1])
            with col_parse_btn1:
                if st.button("🚀 依頼文から各項目を自動入力", type="primary", use_container_width=True, key="btn_apply_parse"):
                    if not raw_msg_input.strip():
                        st.warning("⚠️ メッセージを貼り付けてください。")
                    else:
                        parsed_res = parse_inquiry_message(raw_msg_input)
                        st.session_state["pending_inquiry_parsed"] = parsed_res
                        st.session_state["show_parse_toast"] = True
                        st.rerun()
            with col_parse_btn2:
                if st.button("🧹 貼り付け枠をクリア", use_container_width=True, key="btn_clear_parse"):
                    st.session_state["pending_clear_inquiry"] = True
                    st.rerun()
            if st.session_state.get("last_parse_summary"):
                st.success(f"✨ 自動入力しました → {st.session_state['last_parse_summary']}")

        # 宛名・案件名（全タブ連動）
        col_c_name, col_c_hon = st.columns([3, 1])
        with col_c_name:
            client_name = st.text_input(
                "クライアント名（任意）",
                value=st.session_state.get("t1_client_name", ""),
                key="t1_client_name",
                on_change=sync_client_name,
                args=("t1_client_name",)
            )
        with col_c_hon:
            honorific_options = ["様", "さん", "なし"]
            cur_hon = st.session_state.get("t1_client_honorific", "様")
            hon_idx = honorific_options.index(cur_hon) if cur_hon in honorific_options else 0
            client_honorific = st.selectbox(
                "敬称",
                honorific_options,
                index=hon_idx,
                key="t1_client_honorific",
                on_change=sync_client_honorific,
                args=("t1_client_honorific",)
            )
        project_title = st.text_input(
            "案件名・案件全体の概要（任意）",
            value=st.session_state.get("t1_project_name", ""),
            key="t1_project_name",
            on_change=sync_project_name,
            args=("t1_project_name",)
        )
        _preview_clean_proj = format_project_name_for_message(project_title)
        if project_title.strip() and _preview_clean_proj != project_title.strip():
            st.caption(f"📝 メッセージ本文での表記：**「{_preview_clean_proj}」**（管理用の日付コードは自動で省かれます）")

        genres_list = [
            "番組",
            "CM（15秒・30秒）",
            "YouTube・配信",
            "ドラマ・自主映画",
            "固定単価・レギュラー番組",
            "その他（作業時間計算）"
        ]

        # 複数アイテムの入力ループ
        num_items = len(st.session_state.quote_items)
        items_calculation_results = []

        for idx, item in enumerate(st.session_state.quote_items):
            item_id = item["id"]
            card_title = f"依頼内容 {idx + 1}" if num_items > 1 else "依頼内容"

            with st.container(border=True):
                st.markdown(f'<div style="font-weight: 700; color: #1E3A8A; font-size: 1.05rem; margin-bottom: 0.5rem;">🎬 {card_title}</div>', unsafe_allow_html=True)

                col_g, col_del = st.columns([5, 1])
                with col_g:
                    selected_genre = st.selectbox(
                        "案件ジャンル",
                        genres_list,
                        key=f"genre_{item_id}",
                        index=genres_list.index(item.get("genre", "YouTube・配信")) if item.get("genre") in genres_list else 0
                    )
                    item["genre"] = selected_genre

                with col_del:
                    if num_items > 1:
                        st.write("")
                        st.write("")
                        st.button("🗑️ 削除", key=f"del_item_{item_id}", on_click=remove_quote_item, args=(item_id,))

                item_price_base = 0
                item_detail_text = ""
                item_breakdown_text = ""
                item_display_genre = selected_genre

                # 条件付き入力
                if selected_genre in ["YouTube・配信", "番組", "ドラマ・自主映画"]:
                    c_step, c_num = st.columns([2, 3])
                    with c_step:
                        step_unit = st.radio("増減単位", [5.0, 10.0, 1.0], format_func=lambda x: f"{int(x)}分", horizontal=True, key=f"step_{item_id}")
                    with c_num:
                        dur_key = f"dur_{item_id}"
                        if dur_key not in st.session_state:
                            st.session_state[dur_key] = float(item.get("duration", 15.0))
                        duration_val = st.number_input(
                            "尺（分）",
                            min_value=1.0,
                            max_value=300.0,
                            step=step_unit,
                            key=dur_key
                        )
                        item["duration"] = duration_val

                    # 作業時間目安 & 収録状況工数補正
                    is_drama_genre = (selected_genre == "ドラマ・自主映画")
                    base_calc_price, base_calc_hours = calc_duration_price(duration_val, is_drama=is_drama_genre)

                    col_h1, col_h2 = st.columns([2, 3])
                    with col_h1:
                        st.caption(f"基準作業時間: 約 {base_calc_hours:.1f} 時間")
                    with col_h2:
                        condition_options = [
                            "標準（収録状態良好: ±0h）",
                            "ノイズやや多め（+0.5h / +1,500円）",
                            "ノイズ多め・要整音（+1.0h / +3,000円）",
                            "素材難度高（+2.0h / +6,000円）",
                            "簡易・素材良好（-0.5h / -1,500円）",
                            "手動指定"
                        ]
                        cur_cond = item.get("condition", "標準（収録状態良好: ±0h）")
                        cond_idx = condition_options.index(cur_cond) if cur_cond in condition_options else 0
                        selected_cond = st.selectbox("素材状態・工数補正", condition_options, index=cond_idx, key=f"cond_{item_id}")
                        item["condition"] = selected_cond

                    adj_hours = 0.0
                    if "+0.5h" in selected_cond:
                        adj_hours = 0.5
                    elif "+1.0h" in selected_cond:
                        adj_hours = 1.0
                    elif "+2.0h" in selected_cond:
                        adj_hours = 2.0
                    elif "-0.5h" in selected_cond:
                        adj_hours = -0.5

                    final_hours = max(0.5, base_calc_hours + adj_hours)
                    if "手動指定" in selected_cond:
                        final_hours = st.number_input("手動作業時間（時間）", min_value=0.5, max_value=50.0, value=base_calc_hours, step=0.5, key=f"custom_h_{item_id}")
                        item["custom_hours"] = final_hours

                    item_price_base = int(round(final_hours * 3000))
                    item_detail_text = f"{selected_genre} {duration_val:.1f}分（想定工数：約{final_hours:.1f}h）"
                    item_breakdown_text = f"{duration_val:.1f}分（約{final_hours:.1f}h × 3,000円）= {item_price_base:,}円"

                elif selected_genre == "CM（15秒・30秒）":
                    c_cm1, c_cm2, c_cm3 = st.columns([2, 2, 2])
                    with c_cm1:
                        cm_options = ["通常（3,000円）", "お得意様（2,000円）", "✏️ 単価直接指定"]
                        cur_pat = item.get("cm_pattern", "通常")
                        if "お得意様" in cur_pat:
                            cm_pat_idx = 1
                        elif "直接指定" in cur_pat:
                            cm_pat_idx = 2
                        else:
                            cm_pat_idx = 0
                        cm_pattern = st.radio("取引先パターン", cm_options, index=cm_pat_idx, key=f"cm_pat_{item_id}")
                        item["cm_pattern"] = "お得意様" if "お得意様" in cm_pattern else ("✏️ 単価直接指定" if "直接指定" in cm_pattern else "通常")

                    with c_cm2:
                        price_key = f"cm_price_{item_id}"
                        last_pat_key = f"last_cm_pat_{item_id}"
                        if last_pat_key not in st.session_state:
                            st.session_state[last_pat_key] = item["cm_pattern"]

                        if st.session_state[last_pat_key] != item["cm_pattern"]:
                            if "お得意様" in item["cm_pattern"]:
                                st.session_state[price_key] = 2000
                            elif "通常" in item["cm_pattern"]:
                                st.session_state[price_key] = 3000
                            st.session_state[last_pat_key] = item["cm_pattern"]

                        if price_key not in st.session_state:
                            st.session_state[price_key] = int(item.get("cm_unit_price", 2000 if "お得意様" in cm_pattern else 3000))

                        u_price = st.number_input(
                            "単価（円/本）",
                            min_value=500,
                            max_value=100000,
                            step=500,
                            key=price_key
                        )
                        item["cm_unit_price"] = u_price

                    with c_cm3:
                        cnt_key = f"cm_cnt_{item_id}"
                        if cnt_key not in st.session_state:
                            st.session_state[cnt_key] = int(item.get("cm_count", 1))
                        cm_count = st.number_input(
                            "本数",
                            min_value=1,
                            max_value=100,
                            step=1,
                            key=cnt_key
                        )
                        item["cm_count"] = cm_count

                    # CM素材状態・工数補正
                    col_cm_c1, col_cm_c2 = st.columns([3, 2])
                    with col_cm_c1:
                        cm_condition_options = [
                            "標準（追加補正なし: ±0円）",
                            "ノイズやや多め・整音あり（+1,000円/本）",
                            "ノイズ多め・要整音（+2,000円/本）",
                            "素材難度高・音効増（+3,000円/本）",
                            "まとめ割・お値引き（-500円/本）",
                            "手動補正指定（1本当たりの金額入力）"
                        ]
                        cur_cm_cond = item.get("cm_condition", "標準（追加補正なし: ±0円）")
                        cm_cond_idx = cm_condition_options.index(cur_cm_cond) if cur_cm_cond in cm_condition_options else 0
                        selected_cm_cond = st.selectbox(
                            "素材状態・工数補正（任意）",
                            cm_condition_options,
                            index=cm_cond_idx,
                            key=f"cm_cond_{item_id}"
                        )
                        item["cm_condition"] = selected_cm_cond

                    cm_adj_price = 0
                    if "+1,000円" in selected_cm_cond:
                        cm_adj_price = 1000
                    elif "+2,000円" in selected_cm_cond:
                        cm_adj_price = 2000
                    elif "+3,000円" in selected_cm_cond:
                        cm_adj_price = 3000
                    elif "-500円" in selected_cm_cond:
                        cm_adj_price = -500
                    elif "手動補正指定" in selected_cm_cond:
                        with col_cm_c2:
                            custom_adj_key = f"cm_adj_custom_{item_id}"
                            if custom_adj_key not in st.session_state:
                                st.session_state[custom_adj_key] = int(item.get("cm_custom_adj", 0))
                            cm_adj_price = st.number_input(
                                "1本当たりの手動補正額（円）",
                                min_value=-50000,
                                max_value=50000,
                                step=500,
                                key=custom_adj_key
                            )
                            item["cm_custom_adj"] = cm_adj_price

                    final_unit_price = max(500, u_price + cm_adj_price)
                    item_price_base = final_unit_price * cm_count

                    cond_note = f"（{selected_cm_cond.split('（')[0]}）" if ("±0円" not in selected_cm_cond and "手動" not in selected_cm_cond) else ""
                    item_detail_text = f"CM{cond_note}（{final_unit_price:,}円/本）× {cm_count}本"
                    if cm_adj_price != 0:
                        item_breakdown_text = f"（単価 {u_price:,}円 ＋ 補正 {cm_adj_price:+,}円）× {cm_count}本 = {item_price_base:,}円"
                    else:
                        item_breakdown_text = f"{final_unit_price:,}円 × {cm_count}本 = {item_price_base:,}円"

                elif selected_genre == "固定単価・レギュラー番組":
                    custom_programs = load_custom_programs()
                    prog_options = [f"{p['name']}（{p['price']:,}円/本）" for p in custom_programs]
                    prog_options.append("＋ 新規・一時入力（登録せず直接入力）")

                    cur_fixed = item.get("fixed_choice", prog_options[0] if prog_options else "")
                    f_idx = prog_options.index(cur_fixed) if cur_fixed in prog_options else 0
                    chosen_p = st.selectbox("番組の選択", prog_options, index=f_idx, key=f"fixed_sel_{item_id}")
                    item["fixed_choice"] = chosen_p
                    f_name = ""
                    f_price = 3000

                    if chosen_p == "＋ 新規・一時入力（登録せず直接入力）":
                        cn1, cn2 = st.columns([3, 2])
                        with cn1:
                            f_name = st.text_input("番組名", value=item.get("fixed_name", "レギュラー番組"), key=f"fn_{item_id}")
                            item["fixed_name"] = f_name
                        with cn2:
                            f_price = st.number_input("単価（円/本）", min_value=500, max_value=100000, value=item.get("fixed_price", 3000), step=500, key=f"fp_{item_id}")
                            item["fixed_price"] = f_price
                    else:
                        idx_p = prog_options.index(chosen_p)
                        target_p = custom_programs[idx_p]
                        f_name = target_p["name"]
                        f_price = target_p["price"]
                        item["fixed_name"] = f_name
                        item["fixed_price"] = f_price

                    f_count = st.number_input("制作本数", min_value=1, max_value=100, value=int(item.get("fixed_count", 1)), step=1, key=f"fc_{item_id}")
                    item["fixed_count"] = f_count
                    item_price_base = f_price * f_count
                    item_display_genre = f"固定単価番組（{f_name}）"
                    item_detail_text = f"{f_name}（{f_price:,}円/本）× {f_count}本"
                    item_breakdown_text = f"{f_price:,}円 × {f_count}本 = {item_price_base:,}円"

                elif selected_genre == "その他（作業時間計算）":
                    w_hours = st.number_input("作業時間（時間単位）", min_value=0.5, max_value=200.0, value=float(item.get("work_hours", 2.0)), step=0.5, key=f"wh_{item_id}")
                    item["work_hours"] = w_hours
                    item_price_base = int(round(w_hours * 3000))
                    item_detail_text = f"作業時間計算 {w_hours:.1f}時間（3,000円/h）"
                    item_breakdown_text = f"3,000円 × {w_hours:.1f}h = {item_price_base:,}円"

                # --- 料金の手直し（手動上書き・直接指定） ---
                st.markdown('<div style="margin-top: 0.5rem; padding-top: 0.5rem; border-top: 1px dashed #CBD5E1;"></div>', unsafe_allow_html=True)
                col_ov1, col_ov2 = st.columns([3, 2])
                with col_ov1:
                    flag_key = f"override_flag_{item_id}"
                    is_override = st.checkbox(
                        "✏️ この依頼内容の料金を手直しする",
                        value=st.session_state.get(flag_key, item.get("manual_price_enabled", False)),
                        key=flag_key,
                        help="時間単位の計算に当てはまらない場合や、ご予算・端数調整など、自由な金額を直接指定できます。"
                    )
                    item["manual_price_enabled"] = is_override

                with col_ov2:
                    if is_override:
                        val_key = f"override_val_{item_id}"
                        if val_key not in st.session_state:
                            st.session_state[val_key] = int(item.get("manual_price", item_price_base))

                        custom_price = st.number_input(
                            "手直し後の金額（円）",
                            min_value=0,
                            max_value=10000000,
                            value=int(st.session_state[val_key]),
                            step=500,
                            key=val_key
                        )
                        item["manual_price"] = custom_price
                        diff = custom_price - item_price_base
                        if diff != 0:
                            st.caption(f"💡 自動計算（{item_price_base:,}円）から {diff:+,}円 手直し適用中")
                        item_breakdown_text = f"指定金額 = {custom_price:,}円"
                        item_price_base = custom_price
                    else:
                        st.markdown(f'<div style="text-align: right; font-size: 0.88rem; color: #475569; padding-top: 0.2rem;">小計（自動計算）: <b style="font-size: 1.05rem; color: #1E3A8A;">{item_price_base:,}</b> 円</div>', unsafe_allow_html=True)

                items_calculation_results.append({
                    "id": item_id,
                    "title": card_title,
                    "genre": item_display_genre,
                    "detail": item_detail_text,
                    "breakdown": item_breakdown_text,
                    "price_base": item_price_base
                })
                st.markdown("---")

        # 案件追加ボタン
        st.button("➕ 案件・動画を追加する（例: CMや2本目の番組など）", on_click=add_quote_item, use_container_width=True)

        # 番組マスタ管理
        with st.expander("⚙️ 固定単価番組マスタの登録・削除（一覧管理）"):
            custom_programs = load_custom_programs()
            st.caption("よく受ける番組やレギュラー案件を登録しておくと、「固定単価・レギュラー番組」でいつでも選べるようになります。")
            col_add_name, col_add_price, col_add_btn = st.columns([3, 2, 2])
            with col_add_name:
                new_prog_name = st.text_input("新しい番組名", key="new_p_name")
            with col_add_price:
                new_prog_price = st.number_input("単価（円/本）", min_value=500, max_value=100000, value=3000, step=500, key="new_p_price")
            with col_add_btn:
                st.write("")
                st.write("")
                if st.button("➕ 登録する", use_container_width=True):
                    if new_prog_name.strip():
                        existing_names = [p["name"] for p in custom_programs]
                        if new_prog_name.strip() in existing_names:
                            st.warning("既に同名の番組が登録されています。")
                        else:
                            custom_programs.append({"name": new_prog_name.strip(), "price": int(new_prog_price)})
                            save_custom_programs(custom_programs)
                            st.success(f"「{new_prog_name.strip()}」を登録しました！")
                            st.rerun()
                    else:
                        st.warning("番組名を入力してください。")

            st.markdown("##### 📋 現在登録済みの番組一覧")
            if not custom_programs:
                st.caption("登録済みの番組はありません。")
            else:
                for i, p in enumerate(custom_programs):
                    c_info, c_del = st.columns([4, 1])
                    with c_info:
                        st.write(f"・ **{p['name']}**: {p['price']:,} 円 / 本")
                    with c_del:
                        if st.button("🗑️ 削除", key=f"del_prog_{i}", use_container_width=True):
                            custom_programs.pop(i)
                            save_custom_programs(custom_programs)
                            st.success(f"「{p['name']}」を削除しました。")
                            st.rerun()

        # 全体のお値引き・端数調整（手直し）
        with st.expander("✂️ 全体のお値引き・端数調整（手直し・任意）", expanded=False):
            st.markdown('<div style="font-size: 0.82rem; color: #64748B; margin-bottom: 0.5rem;">合計金額に対して、まとめ割や端数の切り捨て・手動お値引き等を設定できます。</div>', unsafe_allow_html=True)
            col_adj1, col_adj2 = st.columns([3, 2])
            with col_adj1:
                st.text_input(
                    "調整項目名・理由",
                    value=st.session_state.get("quote_overall_adj_note", "端数調整・お値引き"),
                    key="quote_overall_adj_note"
                )
            with col_adj2:
                st.number_input(
                    "調整金額（円 / 値引きはマイナス入力）",
                    value=int(st.session_state.get("quote_overall_adj", 0)),
                    step=500,
                    key="quote_overall_adj",
                    help="合計金額から直接差し引く（または加算する）金額を指定できます。値引きの場合は -1000 のようにマイナスで入力してください。"
                )

        # 税金・表記オプション
        tax_options = ["税込（内税表記）", "税抜（+消費税）", "税込（10%内訳明記）"]
        tax_captions = ["主にココナラ", "主にランサーズ", "企業・請求書向け"]
        cur_tax = st.session_state.get("quote_tax_option", "税込（内税表記）")
        tax_idx = tax_options.index(cur_tax) if cur_tax in tax_options else 0
        tax_option = st.radio(
            "消費税の表示",
            tax_options,
            captions=tax_captions,
            index=tax_idx,
            horizontal=True,
            key="quote_tax_option"
        )

        st.markdown("---")
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-teal">STEP 2</span>
            <span>制作スケジュール（案）の設定</span>
        </div>
        """, unsafe_allow_html=True)

        # スケジュール入力モード判定
        num_items = len(st.session_state.quote_items)
        if num_items > 1:
            schedule_mode_options = [
                "📅 案件ごとに個別に設定（推奨）",
                "📅 全案件まとめて共通設定",
                "✏️ 自由に入力する（ココナラ形式など）"
            ]
        else:
            schedule_mode_options = [
                "📅 カレンダーから設定（おすすめ）",
                "✏️ 自由に入力する（特殊な指定など）"
            ]

        cur_sched_mode = st.session_state.get("quote_sched_mode", schedule_mode_options[0])
        sched_mode_idx = schedule_mode_options.index(cur_sched_mode) if cur_sched_mode in schedule_mode_options else 0
        schedule_mode = st.radio(
            "スケジュールの設定方法",
            schedule_mode_options,
            index=sched_mode_idx,
            horizontal=True,
            key="quote_sched_mode"
        )

        item_schedules = []
        sched_delivery_text = ""
        sched_handover_text = ""
        sched_work_text = ""
        sched_display_style = "📋 案件ごとにまとめて表示（おすすめ）"

        if "案件ごとに個別に設定" in schedule_mode:
            st.caption("💡 各案件の納期・搬入日・作業予定日ごとに「📅 カレンダー」「❓ 未定・要相談」「✏️ 個別入力」を切り替えられます。作業が複数日にまたがる場合は「➕ 作業予定日を追加」で追加できます。")
            for idx, res in enumerate(items_calculation_results):
                item_id = res["id"]
                item_key = f"item_{item_id}"
                item_label = f"{idx + 1}本目：{res['detail'].split('（')[0].strip()}"
                with st.container(border=True):
                    sched_data = render_schedule_inputs(
                        item_key=item_key,
                        item_title=item_label,
                        default_del_days=3 + idx * 4,
                        default_han_days=1 + idx * 3,
                        default_work_days_offset=1 + idx * 3,
                        show_title=True
                    )
                    item_schedules.append(sched_data)

            st.markdown("##### ⚙️ スケジュールの表示・表記設定")
            col_chk1, col_chk2, col_chk3 = st.columns(3)
            with col_chk1:
                use_delivery = st.checkbox("納期を含める", value=st.session_state.get("m_chk_del", True), key="m_chk_del")
            with col_chk2:
                use_handover = st.checkbox("搬入日を含める", value=st.session_state.get("m_chk_han", True), key="m_chk_han")
            with col_chk3:
                use_work = st.checkbox("作業日を含める", value=st.session_state.get("m_chk_wrk", True), key="m_chk_wrk")

            cur_disp_style = st.session_state.get("quote_sched_disp_style", "📋 案件ごとにまとめて表示（おすすめ）")
            disp_style_opts = [
                "📋 案件ごとにまとめて表示（おすすめ）",
                "📑 項目別（納期・搬入・作業日順）に表示"
            ]
            disp_idx = disp_style_opts.index(cur_disp_style) if cur_disp_style in disp_style_opts else 0
            sched_display_style = st.radio(
                "メッセージ内の表記スタイル",
                disp_style_opts,
                index=disp_idx,
                horizontal=True,
                key="quote_sched_disp_style",
                help="お相手へのメッセージ内で、案件ごとにタイムラインをブロック分けして見せるか、納期・搬入日・作業日ごとに箇条書きにするかを選べます。"
            )

        elif "全案件まとめて共通設定" in schedule_mode or "カレンダーから設定" in schedule_mode:
            with st.container(border=True):
                if num_items > 1:
                    st.caption("💡 全案件共通のスケジュールを設定します。各項目で「📅 カレンダー」「❓ 未定・要相談」「✏️ 個別入力」を個別に切り替えられます。")
                else:
                    st.caption("💡 各項目ごとに「📅 カレンダー」「❓ 未定・要相談」「✏️ 個別入力」を個別に切り替えられます。")
                common_data = render_schedule_inputs(
                    item_key="common" if num_items > 1 else "single",
                    item_title="制作スケジュール",
                    default_del_days=3,
                    default_han_days=1,
                    default_work_days_offset=1,
                    show_title=False
                )
                sched_delivery_text = common_data["delivery"]
                sched_handover_text = common_data["handover"]
                sched_work_text = common_data["work"]

            col_chk1, col_chk2, col_chk3 = st.columns(3)
            with col_chk1:
                use_delivery = st.checkbox("納期を含める", value=st.session_state.get("s_chk_del", True), key="s_chk_del")
            with col_chk2:
                use_handover = st.checkbox("搬入日を含める", value=st.session_state.get("s_chk_han", True), key="s_chk_han")
            with col_chk3:
                use_work = st.checkbox("作業日を含める", value=st.session_state.get("s_chk_wrk", True), key="s_chk_wrk")

        else:
            # 自由入力モード
            with st.container(border=True):
                sched_delivery_text = st.text_input(
                    "ご希望納期",
                    value=st.session_state.get("free_delivery_input", ""),
                    key="free_delivery_input"
                )
                sched_handover_text = st.text_input(
                    "データご搬入",
                    value=st.session_state.get("free_handover_input", ""),
                    key="free_handover_input"
                )
                sched_work_text = st.text_input(
                    "作業予定日",
                    value=st.session_state.get("free_work_input", ""),
                    key="free_work_input"
                )

            col_chk1, col_chk2, col_chk3 = st.columns(3)
            with col_chk1:
                use_delivery = st.checkbox("納期を含める", value=st.session_state.get("f_chk_del", True), key="f_chk_del")
            with col_chk2:
                use_handover = st.checkbox("搬入日を含める", value=st.session_state.get("f_chk_han", True), key="f_chk_han")
            with col_chk3:
                use_work = st.checkbox("作業日を含める", value=st.session_state.get("f_chk_wrk", True), key="f_chk_wrk")

        st.markdown("**スケジュールの確保状況（相手に合わせて選択）**")
        res_opts = [
            "⚡ 先着順（新規・通常向け）",
            "🤝 仮確保中（お得意様・リピーター向け）",
            "なし（記載しない）"
        ]
        cur_res = st.session_state.get("quote_sched_res_type", "なし（記載しない）")
        res_idx = res_opts.index(cur_res) if cur_res in res_opts else 2
        schedule_reservation_type = st.radio(
            "スケジュールの案内トーン",
            res_opts,
            index=res_idx,
            horizontal=True,
            key="quote_sched_res_type",
            help="お得意様には「枠をキープしています」、新規の方には「先着順です」と適切なトーンで伝えます。"
        )

        include_delay_note = st.checkbox(
            "搬入遅延に関する注記を含める",
            value=st.session_state.get("quote_inc_delay_note", True),
            help="データ搬入が遅れた場合に納期が後ろ倒しになる可能性の注記です。",
            key="quote_inc_delay_note"
        )

        # 納品仕様・作業内容・音声レベル設定
        st.markdown("---")
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-purple">STEP 3</span>
            <span>納品仕様・作業内容・修正規定</span>
        </div>
        """, unsafe_allow_html=True)
        with st.expander("🎚️ 納品仕様・作業内容・音声レベル設定（詳細）", expanded=True):
            st.markdown("##### 🛠️ 主な作業内容の選択")
            include_work_contents = st.checkbox(
                "メッセージに「主な作業内容」を含める",
                value=st.session_state.get("chk_inc_work_contents", True),
                key="chk_inc_work_contents"
            )

            c_task1 = True
            c_task2 = True
            c_task3 = True
            c_task4 = True
            c_custom_task = ""

            if include_work_contents:
                t_col1, t_col2 = st.columns(2)
                with t_col1:
                    c_task1 = st.checkbox("ノイズ除去", value=st.session_state.get("chk_task1", True), key="chk_task1", help="リップノイズ・部屋鳴り・環境音の低減")
                    c_task2 = st.checkbox("音量・音圧調整", value=st.session_state.get("chk_task2", True), key="chk_task2", help="ラウドネス規準準拠のバランス調整")
                with t_col2:
                    c_task3 = st.checkbox("BGM・効果音MA", value=st.session_state.get("chk_task3", True), key="chk_task3", help="BGM・効果音（SE）のMA処理・整音ミックス")
                    c_task4 = st.checkbox("マスタリング・書出", value=st.session_state.get("chk_task4", True), key="chk_task4", help="マスタリングおよび指定フォーマットでの書き出し")

                c_custom_task = st.text_area(
                    "追加の作業内容（任意・複数行可）",
                    value=st.session_state.get("txt_custom_task", ""),
                    height=85,
                    placeholder="改行して複数入力できます（例：\nフォーリー音・足音等の作成\nパラデータ（ステム音源）の書き出し）",
                    help="改行して入力すると、送信メッセージ側でも1行ずつ箇条書きとして反映されます",
                    key="txt_custom_task"
                )

            st.markdown("---")
            st.markdown("##### 🎚️ 音声仕様・修正規定")
            audio_spec_opts = [
                "平均ラウドネス値 -24.0 LKFS (TP -1.0dBTP以下)",
                "目標ラウドネス値 -14.0 LKFS (TP -1.0dBTP以下)",
                "目標ラウドネス値 -16.0 LKFS (TP -1.0dBTP以下)",
                "クライアント様指定基準に準拠",
                "指定なし（最適なバランスに調整）"
            ]
            cur_spec = st.session_state.get("quote_audio_spec", audio_spec_opts[0])
            spec_idx = audio_spec_opts.index(cur_spec) if cur_spec in audio_spec_opts else 0
            audio_spec = st.selectbox(
                "音声レベル（ラウドネス規準）",
                audio_spec_opts,
                index=spec_idx,
                key="quote_audio_spec"
            )

            include_lufs14_note = False
            if "14.0" in audio_spec:
                include_lufs14_note = st.checkbox(
                    "音質維持に関する注記を含める（-14 LKFSが困難な場合の案内）",
                    value=st.session_state.get("quote_inc_lufs14", False),
                    help="作品の構成や音割れ・ノイズ浮き防止のため、最適な聴きやすさ（-15〜-16 LKFS前後）を優先する旨の案内です。",
                    key="quote_inc_lufs14"
                )

            include_raw_audio_note = st.checkbox(
                "素材状態に関する事前注記を含める（ノイズ過多時の再見積もり予防線）",
                value=st.session_state.get("quote_inc_raw_note", False),
                help="一般的な収録状態を想定した見積もりであり、ノイズが極端に多い場合は再見積もり相談となる旨の事前注記です。",
                key="quote_inc_raw_note"
            )

            audio_fmt_opts = [
                "WAV (48kHz / 24bit)",
                "WAV (48kHz / 16bit)",
                "WAV",
                "WAV + MP3 (320kbps)",
                "ご指定のフォーマット"
            ]
            cur_fmt = st.session_state.get("quote_audio_fmt", audio_fmt_opts[0])
            fmt_idx = audio_fmt_opts.index(cur_fmt) if cur_fmt in audio_fmt_opts else 0
            audio_format = st.selectbox(
                "納品フォーマット",
                audio_fmt_opts,
                index=fmt_idx,
                key="quote_audio_fmt"
            )

            retake_policy_options = [
                "2回まで無料対応（編集直しによる素材差し替え等は別途費用が掛かる場合もございます）",
                "2回まで無料対応（当方のミス・見落とし等は無償対応）",
                "1回まで無料対応（音量バランス等の軽微な微調整）",
                "要相談（修正内容・工数に応じてご相談）",
                "記載しない",
                "✏️ 直接入力"
            ]
            cur_retake = st.session_state.get("quote_retake_choice", "記載しない")
            retake_idx = retake_policy_options.index(cur_retake) if cur_retake in retake_policy_options else 4
            retake_policy_choice = st.selectbox(
                "修正対応の規定",
                retake_policy_options,
                index=retake_idx,
                key="quote_retake_choice"
            )
            if retake_policy_choice == "✏️ 直接入力":
                custom_retake = st.text_input(
                    "修正対応の直接入力",
                    value=st.session_state.get("custom_retake_policy", ""),
                    key="custom_retake_policy"
                )
                retake_policy = custom_retake.strip() if custom_retake.strip() else "記載しない"
            else:
                retake_policy = retake_policy_choice

            include_rework_fee_note = st.checkbox(
                "編集直し・素材差し替えに関する追加費用の注記を含める",
                value=st.session_state.get("quote_inc_rework_note", False),
                help="クライアント都合の映像編集直しや素材差し替え、構成変更による再作業は別途費用相談となる旨の注記です。",
                key="quote_inc_rework_note"
            )

        with st.expander("ℹ️ 料金テーブルの確認（基準レート）"):
            st.markdown("""
            | ジャンル | 5分 (約2h) | 15分 (約3h) | 30分 (約4h) | 60分 (約8h) | 補間レート |
            | :--- | :--- | :--- | :--- | :--- | :--- |
            | **番組** | 6,000円 | 9,000円 | 12,000円 | 24,000円 | 30分超: 400円/分 |
            | **YouTube・配信** | 6,000円 | 9,000円 | 12,000円 | 24,000円 | 30分超: 400円/分 |
            | **ドラマ・自主映画** | 12,000円 | 18,000円 | 24,000円 | 48,000円 | 30分超: 800円/分 |
            
            - **CM（15秒・30秒）**: 通常 3,000円 / お得意様 2,000円（単価の自由指定・素材補正も可能）
            - **固定単価・レギュラー番組**: 番組ごとに設定した単価 × 本数
            - **その他（作業時間計算）**: 1時間あたり 3,000円
            """)

    # --- 全アイテムの合算計算 ---
    items_total = sum(res["price_base"] for res in items_calculation_results)
    overall_adj = int(st.session_state.get("quote_overall_adj", 0))
    overall_note = st.session_state.get("quote_overall_adj_note", "端数調整・お値引き").strip() or "お値引き・調整"
    total_price_base = max(0, items_total + overall_adj)

    # 税計算
    if "10%" in tax_option:
        display_total = int(round(total_price_base * 1.10))
        price_label = f"{display_total:,} 円（税込）"
        tax_detail = f"税抜合計: ¥{total_price_base:,} / 消費税(10%): ¥{int(round(total_price_base * 0.10)):,}"
    elif "税抜" in tax_option:
        display_total = total_price_base
        tax_amount = int(round(total_price_base * 0.10))
        price_label = f"{display_total:,} 円（税抜 / 税込 {display_total + tax_amount:,} 円）"
        tax_detail = f"消費税(10%): ¥{tax_amount:,}"
    else:  # 税込（内税表記）
        display_total = total_price_base
        price_label = f"{display_total:,} 円（税込）"
        tax_detail = f"※上記金額には消費税が含まれております。"

    # --- 右カラム: 計算結果 & メッセージ生成 ---
    with col_result:
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-green">RESULT</span>
            <span>お見積り金額・送信メッセージ</span>
        </div>
        """, unsafe_allow_html=True)

        # 合計金額表示カード（インデントによるコードブロック誤判定を防ぐため1行結合）
        breakdown_items = []
        for res in items_calculation_results:
            breakdown_items.append(
                f'<div class="breakdown-item"><span style="font-weight: 500;">{res["detail"]}</span><span class="breakdown-price">{res["price_base"]:,} 円</span></div>'
            )
        if overall_adj != 0:
            adj_color = "#059669" if overall_adj < 0 else "#2563EB"
            breakdown_items.append(
                f'<div class="breakdown-item" style="color: {adj_color}; font-weight: 600;"><span>✂️ {overall_note}</span><span class="breakdown-price">{overall_adj:+,} 円</span></div>'
            )
        breakdown_html = "".join(breakdown_items)

        metric_card_html = (
            f'<div class="metric-card">'
            f'<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.2rem;">'
            f'<span style="font-size: 0.88rem; font-weight: 700; color: #475569; letter-spacing: 0.5px;">合計お見積り金額</span>'
            f'<span class="tax-note">{tax_detail}</span>'
            f'</div>'
            f'<div class="total-price">{price_label}</div>'
            f'<div class="breakdown-box">'
            f'<div class="breakdown-title">📋 案件別・内訳明細</div>'
            f'{breakdown_html}'
            f'</div>'
            f'</div>'
        )
        st.markdown(metric_card_html, unsafe_allow_html=True)

        client_display_name = format_client_display(client_name, client_honorific)
        client_header = f"{client_display_name}\n\n" if client_display_name else ""
        client_header_short = f"{client_display_name}\n" if client_display_name else ""
        msg_project_title = format_project_name_for_message(project_title)
        project_display = f"「{msg_project_title}」" if msg_project_title else ""

        # スケジュールブロック作成
        schedule_main_text = ""
        schedule_delivery_summary = ""

        if "案件ごとに個別に設定" in schedule_mode and item_schedules:
            if sched_display_style == "📋 案件ごとにまとめて表示（おすすめ）":
                item_blocks = []
                for s in item_schedules:
                    lines = []
                    if use_delivery and s["delivery"].strip():
                        lines.append(f"・ご希望納期： {s['delivery'].strip()}")
                    if use_handover and s["handover"].strip():
                        lines.append(f"・データご搬入： {s['handover'].strip()}")
                    if use_work and s["work"].strip():
                        lines.append(f"・作業予定日： {s['work'].strip()}")
                    if lines:
                        item_blocks.append(f"【{s['title']}】\n" + "\n".join(lines))
                schedule_main_text = "\n\n".join(item_blocks)
            else:
                main_lines = []
                if use_delivery:
                    del_lines = [f"  - {s['title']}： {s['delivery'].strip()}" for s in item_schedules if s["delivery"].strip()]
                    if del_lines:
                        main_lines.append("・ご希望納期：\n" + "\n".join(del_lines))
                if use_handover:
                    han_lines = [f"  - {s['title']}： {s['handover'].strip()}" for s in item_schedules if s["handover"].strip()]
                    if han_lines:
                        main_lines.append("・データご搬入：\n" + "\n".join(han_lines))
                if use_work:
                    work_lines = [f"  - {s['title']}： {s['work'].strip()}" for s in item_schedules if s["work"].strip()]
                    if work_lines:
                        main_lines.append("・作業予定日：\n" + "\n".join(work_lines))
                schedule_main_text = "\n".join(main_lines)

            if use_delivery:
                del_items = []
                for s in item_schedules:
                    if s["delivery"].strip():
                        prefix = s["title"].split("：")[0] if "：" in s["title"] else s["title"]
                        del_items.append(f"{prefix}: {s['delivery'].strip()}")
                schedule_delivery_summary = " / ".join(del_items)
        else:
            lines = []
            if use_delivery and sched_delivery_text.strip():
                lines.append(f"・ご希望納期： {sched_delivery_text.strip()}")
            if use_handover and sched_handover_text.strip():
                lines.append(f"・データご搬入： {sched_handover_text.strip()}")
            if use_work and sched_work_text.strip():
                lines.append(f"・作業予定日： {sched_work_text.strip()}")
            schedule_main_text = "\n".join(lines)
            if use_delivery and sched_delivery_text.strip():
                schedule_delivery_summary = sched_delivery_text.strip()

        schedule_notes = []
        if schedule_reservation_type == "⚡ 先着順（新規・通常向け）":
            schedule_notes.append("※作業予定日は現時点の空き状況に基づく目安となります。スケジュールの仮押さえは行っておりませんので、正式なご依頼（ご購入）の先着順にて確定とさせていただきます。万が一他案件で枠が埋まってしまった場合は、日程の再調整（またはご辞退）をご相談させていただく場合がございます。")
        elif schedule_reservation_type == "🤝 仮確保中（お得意様・リピーター向け）":
            schedule_notes.append("※上記日程にて作業枠を仮確保（キープ）しております。素材のご準備状況やスケジュールの変更などがございましたら、柔軟に調整いたしますのでいつでもお気軽にご相談ください。")

        # 素材受領済みの判定（受領済みの場合は搬入遅延の注記を自動除外）
        is_all_received = False
        if "案件ごとに個別に設定" in schedule_mode and item_schedules:
            is_all_received = all(("受領" in s.get("handover", "") or "搬入済み" in s.get("handover", "")) for s in item_schedules)
        elif sched_handover_text:
            is_all_received = ("受領" in sched_handover_text or "搬入済み" in sched_handover_text)

        if include_delay_note and not is_all_received:
            schedule_notes.append("※データご搬入が予定より遅れた場合、納期が後ろ倒しになる可能性がございます。")

        schedule_block = ""
        if schedule_main_text.strip():
            schedule_block = "■ 制作スケジュール（案）\n" + schedule_main_text.strip()
            if schedule_notes:
                schedule_block += "\n" + "\n".join(schedule_notes)
            schedule_block += "\n\n"

        # 仕様・修正ブロック作成
        spec_lines = [
            f"・フォーマット： {audio_format}",
            f"・音声レベル： {audio_spec}"
        ]
        if include_lufs14_note:
            spec_lines.append("※作品全体のダイナミクス（音の強弱）や静寂の多い構成の場合、過度な音割れやノイズ浮きを防ぎ、聴きやすさを最優先して -15〜-16 LKFS 前後で着地・調整させていただく場合がございます。")
        if retake_policy != "記載しない":
            spec_lines.append(f"・修正対応： {retake_policy}")
        if include_rework_fee_note:
            spec_lines.append("※編集直しによる素材差し替え、新規ナレーションの追加、構成変更等に伴う再作業は、別途費用が掛かる場合もございます。")

        raw_audio_note_text = ""
        if include_raw_audio_note:
            raw_audio_note_text = "\n※上記は一般的な収録状態を想定したお見積りとなります。ノイズが極端に多い場合や極度の音割れ・部屋鳴り等の高度な修復を要する場合は、素材確認後に作業工数に応じた再お見積りをご相談させていただく場合がございます。\n"

        spec_block = "■ 納品データの仕様・修正規定\n" + "\n".join(spec_lines)

        # 内訳リストのテキスト生成
        if len(items_calculation_results) == 1 and overall_adj == 0:
            detail_items_text = f"（内訳：{items_calculation_results[0]['detail']}）"
            simple_items_summary = f"{items_calculation_results[0]['detail']}"
        else:
            detail_lines = ["【内訳明細】"]
            for i, res in enumerate(items_calculation_results):
                detail_lines.append(f"・{i + 1}. {res['detail']}: {res['price_base']:,} 円")
            if overall_adj != 0:
                detail_lines.append(f"・{overall_note}: {overall_adj:+,} 円")
            detail_items_text = "\n" + "\n".join(detail_lines)
            if overall_adj != 0:
                simple_items_summary = f"{len(items_calculation_results)}件合算 ＋ {overall_note}（{overall_adj:+,}円）"
            else:
                simple_items_summary = f"{len(items_calculation_results)}件合算（{items_calculation_results[0]['genre']} ほか）"

        # 主な作業内容ブロック作成
        work_block_coconala = ""
        work_block_detailed = ""

        if include_work_contents:
            tasks_coconala = []
            tasks_detailed = []

            if c_task1:
                tasks_coconala.append("・ノイズ除去（リップノイズ・部屋鳴り・環境音の低減）")
                tasks_detailed.append("音声素材のノイズ低減（リップノイズ・空調音・ヒスノイズ除去）")
            if c_task2:
                tasks_coconala.append("・音量・音圧バランス調整（ラウドネス規準準拠）")
                tasks_detailed.append("話者ごとの音量・声質バランスの調整（EQ・コンプレッサー処理）")
            if c_task3:
                tasks_coconala.append("・BGM・効果音（SE）のMA処理・整音ミックス")
                tasks_detailed.append("BGM・SE（効果音）の配置および適切なダッキング処理")
            if c_task4:
                tasks_coconala.append("・マスタリングおよび指定フォーマットでの書き出し")
                tasks_detailed.append("規定ラウドネス値に合わせた最終マスタリング")
            if c_custom_task.strip():
                for line in c_custom_task.strip().splitlines():
                    cleaned_line = line.strip()
                    if cleaned_line:
                        if cleaned_line.startswith(("・", "-", "*")):
                            coc_line = cleaned_line
                            det_line = re.sub(r'^[・\-*]\s*', '', cleaned_line)
                        else:
                            coc_line = f"・{cleaned_line}"
                            det_line = cleaned_line
                        tasks_coconala.append(coc_line)
                        tasks_detailed.append(det_line)

            if tasks_coconala:
                work_block_coconala = "■ 主な作業内容\n" + "\n".join(tasks_coconala)
            if tasks_detailed:
                work_block_detailed = "━━━━━━━━━━━━━━━━━━━━━━━━━━\n【作業工程・内容】\n" + "\n".join([f"{i+1}. {t}" for i, t in enumerate(tasks_detailed)])

        coconala_work_part = f"\n\n{work_block_coconala}\n" if work_block_coconala else ""
        detailed_work_part = f"\n\n{work_block_detailed}" if work_block_detailed else ""

        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-blue">MESSAGE</span>
            <span>コピペ用送信メッセージ</span>
        </div>
        """, unsafe_allow_html=True)

        col_t1_opt1, col_t1_opt2 = st.columns([1, 1])
        with col_t1_opt1:
            cur_greet_t1 = st.session_state.get("t1_greeting_choice", st.session_state.get("proj_greeting_type", GREETING_OPTIONS[0]))
            greet_t1_idx = GREETING_OPTIONS.index(cur_greet_t1) if cur_greet_t1 in GREETING_OPTIONS else 0
            selected_greet_t1 = st.radio(
                "🤝 取引関係（冒頭の挨拶文）",
                GREETING_OPTIONS,
                index=greet_t1_idx,
                horizontal=True,
                key="t1_greeting_choice",
                on_change=sync_greeting_type,
                args=("t1_greeting_choice",)
            )
        with col_t1_opt2:
            cur_sig_t1 = st.session_state.get("t1_sig_choice", st.session_state.get("proj_signature_type", "なし"))
            if cur_sig_t1 == "ココナラ・ランサーズ用":
                cur_sig_t1 = "ココナラ用"
            sig_t1_idx = SIG_OPTIONS.index(cur_sig_t1) if cur_sig_t1 in SIG_OPTIONS else 0
            selected_sig_t1 = st.radio(
                "🖋️ 末尾の署名を選択",
                SIG_OPTIONS,
                index=sig_t1_idx,
                horizontal=True,
                key="t1_sig_choice",
                on_change=sync_signature_type,
                args=("t1_sig_choice",)
            )

        sig_append_t1 = get_signature_text(selected_sig_t1)
        is_new_t1 = "初回" in selected_greet_t1

        # パターン1: ココナラ・クラウドソーシング特化型
        if is_new_t1:
            greet_coconala = f"{client_header}はじめまして。この度はお声がけいただき誠にありがとうございます！\nご相談いただきました{project_display}MAのお見積もり・スケジュール案をご案内いたします。"
        else:
            greet_coconala = f"{client_header}いつもお世話になっております。\nご相談いただきました{project_display}MAのお見積もり・スケジュール案をお送りいたします。"

        quote_msg_coconala = f"""{greet_coconala}

■ お見積り金額
合計： {price_label}
{detail_items_text}
{raw_audio_note_text}
{schedule_block}{spec_block}{coconala_work_part}
上記内容でご検討のほど、よろしくお願いいたします。
日程やご予算についてのご相談もお気軽にお知らせください。""" + sig_append_t1

        # パターン2: シンプル（チャット・即答用）
        simple_sched = f"\n・希望納期: {schedule_delivery_summary.strip()}" if schedule_delivery_summary.strip() else ""
        if schedule_reservation_type == "⚡ 先着順（新規・通常向け）":
            simple_sched_note = "\n※スケジュールは正式ご依頼の先着順で確定となります。"
        elif schedule_reservation_type == "🤝 仮確保中（お得意様・リピーター向け）":
            simple_sched_note = "\n※取り急ぎ上記日程で作業枠を仮確保しております！"
        else:
            simple_sched_note = ""

        if is_new_t1:
            greet_simple = f"{client_header_short}はじめまして！お問い合わせいただきありがとうございます。\nご相談いただきました{project_display}MAのお見積もりです。"
        else:
            greet_simple = f"{client_header_short}お世話になっております！\nご相談いただきました{project_display}MAのお見積もりです。"

        quote_msg_simple = f"""{greet_simple}

【お見積り】
・内容: {simple_items_summary}
・合計金額: {price_label}{simple_sched}{simple_sched_note}

仕様や日程のご相談も柔軟に対応可能ですので、ご確認のほどよろしくお願いいたします！""" + sig_append_t1

        # パターン3: ビジネスメール・詳細版
        if is_new_t1:
            greet_detailed = f"{client_header}初めまして。この度はお問い合わせいただき誠にありがとうございます。\nご相談いただきました{project_display}MAにつきまして、お見積もりと制作進行案をご案内申し上げます。"
        else:
            greet_detailed = f"{client_header}いつもお世話になっております。\nご相談いただきました{project_display}MAにつきまして、お見積もりと制作進行案をご案内申し上げます。"

        quote_msg_detailed = f"""{greet_detailed}

━━━━━━━━━━━━━━━━━━━━━━━━━━
【お見積もり内容】
・合計金額 : {price_label}
{detail_items_text}
━━━━━━━━━━━━━━━━━━━━━━━━━━
{raw_audio_note_text}
{schedule_block}{spec_block}{detailed_work_part}

━━━━━━━━━━━━━━━━━━━━━━━━━━
スケジュール等につきまして、調整のご要望がございましたらお申し付けくださいませ。
ご検討のほど、何卒よろしくお願い申し上げます。""" + sig_append_t1

        st.markdown("""
        <div class="copy-tip">
            💡 各タブ右上の <b>📋（コピーアイコン）</b> をクリックすると、一瞬でクリップボードにコピーできます。
        </div>
        """, unsafe_allow_html=True)

        q_tab1, q_tab2, q_tab3 = st.tabs([
            "🌟 ココナラ・案件提案用（スケジュール・仕様入り）",
            "⚡ シンプル版（チャット用）",
            "📋 詳細版（ビジネスメール用）"
        ])

        with q_tab1:
            st.code(quote_msg_coconala, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=quote_msg_coconala, height=350, key="edit_coconala")

        with q_tab2:
            st.code(quote_msg_simple, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=quote_msg_simple, height=200, key="edit_simple")

        with q_tab3:
            st.code(quote_msg_detailed, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=quote_msg_detailed, height=350, key="edit_detailed")


# ==========================================
# タブ2: 業務連絡・ファイル送信メッセージ
# ==========================================
with tab2:
    col_comm_input, col_comm_result = st.columns([1, 1], gap="large")

    with col_comm_input:
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-blue">STEP 1</span>
            <span>メッセージ設定・URL・コメント</span>
        </div>
        """, unsafe_allow_html=True)

        col_comm_c1, col_comm_c2 = st.columns([3, 1])
        with col_comm_c1:
            comm_client_name = st.text_input(
                "宛名 / クライアント名（任意）",
                value=st.session_state.get("t2_client_name", ""),
                key="t2_client_name",
                on_change=sync_client_name,
                args=("t2_client_name",)
            )
        with col_comm_c2:
            honorific_options = ["様", "さん", "なし"]
            cur_t2_hon = st.session_state.get("t2_client_honorific", "様")
            hon_t2_idx = honorific_options.index(cur_t2_hon) if cur_t2_hon in honorific_options else 0
            comm_client_honorific = st.selectbox(
                "敬称",
                honorific_options,
                index=hon_t2_idx,
                key="t2_client_honorific",
                on_change=sync_client_honorific,
                args=("t2_client_honorific",)
            )

        c_comm_p1, c_comm_p2 = st.columns([1, 1])
        with c_comm_p1:
            comm_project_name = st.text_input(
                "案件名（任意）",
                value=st.session_state.get("t2_project_name", ""),
                key="t2_project_name",
                on_change=sync_project_name,
                args=("t2_project_name",)
            )
        with c_comm_p2:
            comm_file_type = st.selectbox(
                "ファイルの種類",
                [
                    "ミックスファイル",
                    "初稿ミックス音源",
                    "修正版ミックス音源",
                    "完パケ（マスタリング済み）データ",
                    "パラデータ・ステム音源",
                    "MA済み映像データ",
                    "✏️ 直接指定"
                ],
                key="comm_file_type"
            )
            if comm_file_type == "✏️ 直接指定":
                comm_file_custom = st.text_input(
                    "ファイル種別の直接入力",
                    key="comm_file_custom"
                )
                file_label = comm_file_custom.strip() if comm_file_custom.strip() else "ファイル"
            else:
                file_label = comm_file_type

        comm_pattern = st.selectbox(
            "📋 定型文テンプレート（シチュエーション）",
            [
                "🎵 ファイル送付（基本・シンプル）",
                "🎧 初稿・ラフミックス送付（確認依頼）",
                "🔄 修正版ファイル送付（差し替え）",
                "📦 最終完成データ納品（検収依頼）",
                "📥 素材受領・作業着手のご連絡",
                "⏳ 連絡途絶時の確認・正式納品（クローズ案内）",
                "💬 自由作成（カスタム）"
            ],
            key="comm_pattern"
        )

        comm_url = st.text_area(
            "🔗 ファイルダウンロードURL（ギガファイル便、Google Drive等）",
            height=90,
            key="comm_url"
        )

        comm_url_meta = st.text_input(
            "⏳ 保持期限・DLキー等（任意）",
            key="comm_url_meta"
        )

        comm_free_text = st.text_area(
            "📝 自由コメント・特記事項・連絡事項（任意）",
            height=120,
            key="comm_free_text"
        )

        comm_closing = st.selectbox(
            "🤝 締めの挨拶",
            [
                "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。",
                "ご確認のほど、よろしくお願いいたします。",
                "気になる点や微調整のご希望がございましたら、お気軽にお申し付けください。",
                "問題ございませんでしたら、検収・正式納品のお手続きへお進みいただけますと幸いです。",
                "締めの挨拶なし（自由コメントのみで終了）"
            ],
            key="comm_closing"
        )

        col_t2_opt1, col_t2_opt2 = st.columns([1, 1])
        with col_t2_opt1:
            cur_greet_t2 = st.session_state.get("t2_greeting_choice", st.session_state.get("proj_greeting_type", GREETING_OPTIONS[0]))
            greet_t2_idx = GREETING_OPTIONS.index(cur_greet_t2) if cur_greet_t2 in GREETING_OPTIONS else 0
            comm_greet = st.radio(
                "🤝 取引関係（冒頭の挨拶文）",
                GREETING_OPTIONS,
                index=greet_t2_idx,
                horizontal=True,
                key="t2_greeting_choice",
                on_change=sync_greeting_type,
                args=("t2_greeting_choice",)
            )
        with col_t2_opt2:
            cur_sig_t2 = st.session_state.get("t2_sig_choice", st.session_state.get("proj_signature_type", "なし"))
            if cur_sig_t2 == "ココナラ・ランサーズ用":
                cur_sig_t2 = "ココナラ用"
            sig_t2_idx = SIG_OPTIONS.index(cur_sig_t2) if cur_sig_t2 in SIG_OPTIONS else 0
            comm_sig = st.radio(
                "🖋️ メッセージ末尾の署名を選択",
                SIG_OPTIONS,
                index=sig_t2_idx,
                horizontal=True,
                key="t2_sig_choice",
                on_change=sync_signature_type,
                args=("t2_sig_choice",)
            )

    # --- メッセージ生成ロジック ---
    def generate_comm_msg(tone: str) -> str:
        c_disp = format_client_display(comm_client_name, comm_client_honorific)
        c_header = f"{c_disp}\n\n" if c_disp else ""
        clean_comm_proj = format_project_name_for_message(comm_project_name)
        proj_prefix = f"「{clean_comm_proj}」の" if clean_comm_proj else ""

        url_lines = []
        if comm_url.strip():
            url_lines.append(comm_url.strip())
        if comm_url_meta.strip():
            url_lines.append(f"※{comm_url_meta.strip()}")
        url_section = "\n".join(url_lines)

        comment_section = comm_free_text.strip()

        closing_text = ""
        if comm_closing != "締めの挨拶なし（自由コメントのみで終了）":
            if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                if tone == "simple":
                    closing_text = "ご確認よろしくお願いいたします。\n気になる点ございましたらご連絡ください。"
                elif tone == "standard":
                    closing_text = "ご確認のほど、よろしくお願いいたします。\n気になる点やご要望などがございましたら、いつでもお気軽にご連絡ください。"
                else:
                    closing_text = "恐れ入りますが、内容をご確認いただけますようお願い申し上げます。\n修正や追加のご要望がございましたら、何なりとお申し付けくださいませ。"
            else:
                closing_text = comm_closing

        sig_text = get_signature_text(comm_sig)
        is_new_t2 = "初回" in comm_greet

        if comm_pattern == "🎵 ファイル送付（基本・シンプル）":
            if is_new_t2:
                if tone == "simple":
                    greeting = "初めまして！"
                    lead = f"{file_label}お送りします。"
                elif tone == "standard":
                    greeting = "初めまして、この度はお声がけいただき誠にありがとうございます！"
                    lead = f"{proj_prefix}{file_label}をお送りいたします。"
                else:
                    greeting = "初めまして。この度はご依頼を賜り誠にありがとうございます。"
                    lead = f"ご依頼いただいておりました{proj_prefix}{file_label}の書き出しが完了いたしましたので、ダウンロードURLをご案内申し上げます。"
            else:
                if tone == "simple":
                    greeting = "お世話になります。"
                    lead = f"{file_label}お送りします。"
                elif tone == "standard":
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}{file_label}をお送りいたします。"
                else:
                    greeting = "いつもお世話になっております。"
                    lead = f"ご依頼いただいておりました{proj_prefix}{file_label}の書き出しが完了いたしましたので、ダウンロードURLをご案内申し上げます。"

        elif comm_pattern == "🎧 初稿・ラフミックス送付（確認依頼）":
            if is_new_t2:
                if tone == "simple":
                    greeting = "初めまして！"
                    lead = f"{proj_prefix}{file_label}（初稿）の作業が完了しましたのでお送りします。"
                    if not comment_section:
                        comment_section = "全体の音量感やバランス等をご確認いただけますと幸いです。"
                elif tone == "standard":
                    greeting = "初めまして、この度は初めてのご依頼をいただき誠にありがとうございます！"
                    lead = f"{proj_prefix}{file_label}（初稿）を作成いたしましたので、音源データをお送りいたします。"
                    if not comment_section:
                        comment_section = "話者の聞き取りやすさや、BGM・効果音（SE）とのバランスを中心にご確認いただけますと幸いです。"
                else:
                    greeting = "初めまして。この度は制作のご用命を賜り厚く御礼申し上げます。"
                    lead = f"{proj_prefix}{file_label}の一次編集（初稿）作業が完了いたしましたので、共有データをお送り申し上げます。"
                    if not comment_section:
                        comment_section = "規定仕様および全体のバランス調整を行っております。ご視聴いただき、ご意見や調整希望がございましたらお知らせください。"
            else:
                if tone == "simple":
                    greeting = "お世話になります。"
                    lead = f"{proj_prefix}{file_label}（初稿）の作業が完了しましたのでお送りします。"
                    if not comment_section:
                        comment_section = "全体の音量感やバランス等をご確認いただけますと幸いです。"
                elif tone == "standard":
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}{file_label}（初稿）を作成いたしましたので、音源データをお送りいたします。"
                    if not comment_section:
                        comment_section = "話者の聞き取りやすさや、BGM・効果音（SE）とのバランスを中心にご確認いただけますと幸いです。"
                else:
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}{file_label}の一次編集（初稿）作業が完了いたしましたので、共有データをお送り申し上げます。"
                    if not comment_section:
                        comment_section = "規定仕様および全体のバランス調整を行っております。ご視聴いただき、ご意見や調整希望がございましたらお知らせください。"

        elif comm_pattern == "🔄 修正版ファイル送付（差し替え）":
            if tone == "simple":
                greeting = "お世話になります。"
                lead = f"ご指示いただいた修正を反映した{file_label}をお送りします。"
            elif tone == "standard":
                greeting = "いつもお世話になっております。"
                lead = f"ご指示いただきました修正箇所を反映した{file_label}をお送りいたします。"
            else:
                greeting = "いつもお世話になっております。"
                lead = f"過日ご指示を賜りました修正箇所につきまして、反映および再調整を行った{file_label}をお送り申し上げます。"

        elif comm_pattern == "📦 最終完成データ納品（検収依頼）":
            if is_new_t2:
                if tone == "simple":
                    greeting = "初めましてのお取引ありがとうございました！"
                    lead = f"{proj_prefix}最終完成データ（{file_label}）をお送りします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "問題ございませんでしたら、このまま検収・完了のお手続きへお進みいただけますと幸いです。\nどうぞよろしくお願いいたします。"
                elif tone == "standard":
                    greeting = "初めましてのお取引となりましたが、大変スムーズにご対応いただきありがとうございました！"
                    lead = f"{proj_prefix}すべての音声編集（MA）工程が完了いたしましたので、最終納品データをお送りいたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "データをご確認いただき、問題がないようでしたら完了のお手続き（検収・評価）へお進みいただけますと幸いです。\nこの度は初めてのご依頼をいただき、誠にありがとうございました！"
                else:
                    greeting = "初めましてのお取引を賜り、誠にありがとうございました。"
                    lead = f"{proj_prefix}すべての整音およびマスタリング工程が完了いたしましたので、最終完パケデータ一式をご納品申し上げます。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "最終データをご査収いただき、問題がございませんでしたら検収のお手続きを賜りますようお願い申し上げます。\n今後とも何卒よろしくお願い申し上げます。"
            else:
                if tone == "simple":
                    greeting = "お世話になります。"
                    lead = f"{proj_prefix}最終完成データ（{file_label}）をお送りします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "問題ございませんでしたら、このまま検収・完了のお手続きへお進みいただけますと幸いです。\nどうぞよろしくお願いいたします。"
                elif tone == "standard":
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}すべての音声編集（MA）工程が完了いたしましたので、最終納品データをお送りいたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "データをご確認いただき、問題がないようでしたら完了のお手続き（検収・評価）へお進みいただけますと幸いです。\nこの度はご依頼いただき、誠にありがとうございました！"
                else:
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}すべての整音およびマスタリング工程が完了いたしましたので、最終完パケデータ一式をご納品申し上げます。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "最終データをご査収いただき、問題がございませんでしたら検収のお手続きを賜りますようお願い申し上げます。\n今後とも何卒よろしくお願い申し上げます。"

        elif comm_pattern == "📥 素材受領・作業着手のご連絡":
            if is_new_t2:
                if tone == "simple":
                    greeting = "初めまして！"
                    lead = f"素材データ（{file_label}）を無事受領いたしました。ご手配ありがとうございます。\nこれより作業に着手いたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "初稿の仕上がりまで今しばらくお待ちください。よろしくお願いいたします。"
                elif tone == "standard":
                    greeting = "初めまして、この度はご依頼いただき誠にありがとうございます！"
                    lead = f"{proj_prefix}作業素材一式を無事に受領・確認いたしました。迅速なご手配をいただき心より感謝申し上げます。\nこれより音声編集（MA）作業に着手させていただきます。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "予定スケジュールに沿って丁寧に進めてまいります。初稿のお届けまで今しばらくお待ちくださいませ。\n引き続きよろしくお願いいたします。"
                else:
                    greeting = "初めまして。この度はご依頼を賜り誠にありがとうございます。"
                    lead = f"ご手配いただきました{proj_prefix}制作素材一式を確かに受領いたしました。迅速にご対応いただき厚く御礼申し上げます。\nこれより規定仕様に準拠した整音・ミックス作業を開始いたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "予定納期に向けて進捗を進めてまいりますので、何卒よろしくお願い申し上げます。"
            else:
                if tone == "simple":
                    greeting = "お世話になります。"
                    lead = f"素材データ（{file_label}）を無事受領いたしました。ご手配ありがとうございます。\nこれより作業に着手いたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "初稿の仕上がりまで今しばらくお待ちください。よろしくお願いいたします。"
                elif tone == "standard":
                    greeting = "いつもお世話になっております。"
                    lead = f"{proj_prefix}作業素材一式を無事に受領・確認いたしました。迅速なご手配をいただき誠にありがとうございます。\nこれより音声編集（MA）作業に着手させていただきます。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "予定スケジュールに沿って丁寧に進めてまいります。初稿のお届けまで今しばらくお待ちくださいませ。\n引き続きよろしくお願いいたします。"
                else:
                    greeting = "いつもお世話になっております。"
                    lead = f"ご手配いただきました{proj_prefix}制作素材一式を確かに受領いたしました。迅速にご対応いただき厚く御礼申し上げます。\nこれより規定仕様に準拠した整音・ミックス作業を開始いたします。"
                    if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                        closing_text = "予定納期に向けて進捗を進めてまいりますので、何卒よろしくお願い申し上げます。"

        elif comm_pattern == "⏳ 連絡途絶時の確認・正式納品（クローズ案内）":
            if tone == "simple":
                greeting = "お世話になります。"
                lead = f"大変恐縮ですが、一定期間ご連絡がストップしておりますため、進行の都合上、本メッセージをもちまして一旦「正式な納品」とさせていただきます。"
                if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                    closing_text = "納品データをご確認いただき、何かございましたらメッセージにてお気軽にご連絡ください。\nどうぞよろしくお願いいたします。"
            elif tone == "standard":
                greeting = "お世話になっております。" if is_new_t2 else "いつもお世話になっております。"
                lead = f"大変恐縮ですが、{proj_prefix}一定期間ご連絡がストップしておりますため、進行の都合上、本メッセージをもちまして一旦「正式な納品」とさせていただきます。"
                if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                    closing_text = "なお、納品データをご確認いただき、万が一修正や微調整のご要望などがございましたら、お取引完了後でも責任を持って対応させていただきますのでご安心ください。\nこの度はご依頼いただき誠にありがとうございました。"
            else:
                greeting = "お世話になっております。" if is_new_t2 else "いつもお世話になっております。"
                lead = f"{proj_prefix}作業完了データのご案内後、一定期間ご返信をいただけておりませんため、制作進行およびシステム規定の都合上、誠に恐縮ながら本メッセージをもちまして「正式な納品」の手続きとさせていただきます。"
                if comm_closing == "ご確認よろしくお願いいたします。気になる点ございましたらご連絡ください。":
                    closing_text = "仕上がりデータをご確認いただき、不都合な点や追加のご要望などがございましたら、クローズ後でも何なりとお申し付けください。\nこれまでのお取引に心より感謝申し上げます。何卒よろしくお願い申し上げます。"

        else:  # 💬 自由作成（カスタム）
            if is_new_t2:
                greeting = "初めまして！" if tone == "simple" else ("初めまして、この度はお声がけいただき誠にありがとうございます。" if tone == "standard" else "初めまして。この度はお問い合わせいただき誠にありがとうございます。")
            else:
                greeting = "お世話になります。" if tone == "simple" else ("いつもお世話になっております。" if tone == "standard" else "いつもお世話になっております。")
            lead = ""

        # 各ブロックの結合
        parts = []
        if c_header:
            parts.append(c_header.strip())
        
        greeting_block = f"{greeting}\n{lead}" if lead else greeting
        parts.append(greeting_block.strip())

        if url_section:
            parts.append(url_section.strip())

        if comment_section:
            parts.append(comment_section.strip())

        if closing_text:
            parts.append(closing_text.strip())

        if sig_text.strip():
            parts.append(sig_text.strip())

        raw_msg = "\n\n".join(parts)
        cleaned_msg = re.sub(r'\n{3,}', '\n\n', raw_msg.strip())
        return cleaned_msg

    comm_msg_simple = generate_comm_msg("simple")
    comm_msg_standard = generate_comm_msg("standard")
    comm_msg_formal = generate_comm_msg("formal")

    with col_comm_result:
        st.markdown("""
        <div class="section-title">
            <span class="step-badge step-badge-teal">STEP 2</span>
            <span>送信メッセージの確認・コピー</span>
        </div>
        <div class="copy-tip">
            💡 各タブ右上の <b>📋（コピーアイコン）</b> をクリックすると、一瞬でクリップボードにコピーできます。
        </div>
        """, unsafe_allow_html=True)

        comm_subtab1, comm_subtab2, comm_subtab3 = st.tabs([
            "⚡ シンプル（短文チャット用）",
            "📝 標準（丁寧・親しみ）",
            "👔 フォーマル（ビジネス用）"
        ])

        with comm_subtab1:
            st.markdown("##### ⚡ シンプル版（要点直球・短文）")
            st.code(comm_msg_simple, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=comm_msg_simple, height=220, key="edit_comm_simple")

        with comm_subtab2:
            st.markdown("##### 📝 標準版（バランス・親しみやすい丁寧さ）")
            st.code(comm_msg_standard, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=comm_msg_standard, height=250, key="edit_comm_std")

        with comm_subtab3:
            st.markdown("##### 👔 フォーマル版（ビジネス・企業向け）")
            st.code(comm_msg_formal, language="markdown")
            with st.expander("✏️ テキストを直接編集してコピーしたい場合"):
                st.text_area("編集用テキストエリア", value=comm_msg_formal, height=280, key="edit_comm_formal")


# ==========================================
# タブ3: 評価コメント作成
# ==========================================
with tab3:
    # --- STEP 1: 取引状況・設定（上部パネル・全幅） ---
    with st.container(border=True):
        st.markdown("""
        <div class="section-title" style="margin-bottom: 8px;">
            <span class="step-badge step-badge-blue">STEP 1</span>
            <span>取引状況・メッセージ設定</span>
        </div>
        """, unsafe_allow_html=True)

        col_t3_c1, col_t3_c2, col_t3_c3 = st.columns([3, 1.2, 3.8])
        with col_t3_c1:
            eval_client_name = st.text_input(
                "クライアント名（任意）",
                value=st.session_state.get("t3_client_name", ""),
                key="t3_client_name",
                on_change=sync_client_name,
                args=("t3_client_name",)
            )
        with col_t3_c2:
            honorific_options = ["様", "さん", "なし"]
            cur_t3_hon = st.session_state.get("t3_client_honorific", "様")
            hon_t3_idx = honorific_options.index(cur_t3_hon) if cur_t3_hon in honorific_options else 0
            eval_client_honorific = st.selectbox(
                "敬称",
                honorific_options,
                index=hon_t3_idx,
                key="t3_client_honorific",
                on_change=sync_client_honorific,
                args=("t3_client_honorific",)
            )
        with col_t3_c3:
            eval_project_name = st.text_input(
                "案件名（任意）",
                value=st.session_state.get("t3_project_name", ""),
                key="t3_project_name",
                on_change=sync_project_name,
                args=("t3_project_name",)
            )

        col_t3_opt1, col_t3_opt2 = st.columns([1, 1])
        with col_t3_opt1:
            cur_greet_t3 = st.session_state.get("t3_greeting_choice", st.session_state.get("proj_greeting_type", GREETING_OPTIONS[0]))
            greet_t3_idx = GREETING_OPTIONS.index(cur_greet_t3) if cur_greet_t3 in GREETING_OPTIONS else 0
            eval_greet = st.radio(
                "🤝 取引関係（冒頭の挨拶文）",
                GREETING_OPTIONS,
                index=greet_t3_idx,
                horizontal=True,
                key="t3_greeting_choice",
                on_change=sync_greeting_type,
                args=("t3_greeting_choice",)
            )
        with col_t3_opt2:
            cur_sig_t3 = st.session_state.get("t3_sig_choice", st.session_state.get("proj_signature_type", "なし"))
            if cur_sig_t3 == "ココナラ・ランサーズ用":
                cur_sig_t3 = "ココナラ用"
            sig_t3_idx = SIG_OPTIONS.index(cur_sig_t3) if cur_sig_t3 in SIG_OPTIONS else 0
            eval_sig = st.radio(
                "🖋️ 署名を選択",
                SIG_OPTIONS,
                index=sig_t3_idx,
                horizontal=True,
                key="t3_sig_choice",
                on_change=sync_signature_type,
                args=("t3_sig_choice",)
            )

        col_t3_imp1, col_t3_imp2 = st.columns([2, 1])
        with col_t3_imp1:
            impression_options = ["とてもスムーズ", "普通", "少し時間がかかった", "連絡途絶（返信なし・音信不通）"]
            cur_imp = st.session_state.get("eval_impression", "とてもスムーズ")
            imp_idx = impression_options.index(cur_imp) if cur_imp in impression_options else 0
            impression = st.selectbox(
                "やり取りの印象",
                impression_options,
                index=imp_idx,
                help="相手の対応スピードややり取りの円滑さに合わせてコメントのトーンを自動調整します。",
                key="eval_impression"
            )
        with col_t3_imp2:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            appeal_flag = st.checkbox(
                "次回へのアピールを含める",
                value=st.session_state.get("eval_appeal_flag", True),
                help="チェックを入れると「また音声編集でお困りならお声がけください」といった一文を末尾に追加します。",
                key="eval_appeal_flag"
            )

    # --- 評価・納品コメント生成ロジック ---
    c_eval_disp = format_client_display(eval_client_name, eval_client_honorific)
    eval_hdr = f"{c_eval_disp}\n\n" if c_eval_disp else ""
    eval_hdr_short = f"{c_eval_disp}\n" if c_eval_disp else ""
    clean_eval_proj = format_project_name_for_message(eval_project_name)
    target_project = f"「{clean_eval_proj}」の" if clean_eval_proj else ""
    is_new_t3 = "初回" in eval_greet

    # アピール文（トーン別）
    appeal_short = " また音声編集でお困りの際は気軽にお声がけください！" if appeal_flag else ""
    appeal_standard = "\n\nまた今後、音声編集（MA）やノイズ処理等でお困りの際や別案件がございましたら、ぜひお気軽にお声がけいただけますと幸いです。" if appeal_flag else ""
    appeal_formal = "\n\nなお、今後とも音声編集（MA）や整音作業等のご相談がございましたら、誠心誠意ご対応させていただきますので、何卒お気軽にお申し付けくださいませ。" if appeal_flag else ""
    appeal_review = " また音声編集でお困りの際はぜひお声がけください！" if appeal_flag else ""

    sig_eval_append = get_signature_text(eval_sig)

    # 1. 評価コメント（レビュー短文集：ココナラ・ランサーズ等の相手評価欄用）
    if impression == "とてもスムーズ":
        if is_new_t3:
            review_patterns = [
                (
                    "① 定番・初取引感謝（最もおすすめ）",
                    f"この度は初めてのご依頼をいただき誠にありがとうございました！ご指示や素材のご手配が非常に的確で、終始安心してお取引を進めることができました。{appeal_review}今後ともよろしくお願いいたします。"
                ),
                (
                    "② 最短・1行シンプル（初取引）",
                    f"初めてのお取引でしたが、スムーズで気持ちの良いやり取りをありがとうございました！また機会がございましたらよろしくお願いいたします。"
                ),
                (
                    "③ 迅速なレスポンス称賛（初取引）",
                    f"迅速かつ丁寧にご対応いただき、初めてのご依頼ながら大変スムーズに進行できました。{appeal_review}またいつでもお気軽にお声がけください。"
                ),
                (
                    "④ 丁寧なやり取り感謝",
                    f"終始とても丁寧にご対応いただき、安心してお取引をさせていただきました。またのご縁を心よりお待ちしております！"
                )
            ]
        else:
            review_patterns = [
                (
                    "① 定番・迅速丁寧（最もおすすめ）",
                    f"迅速かつ丁寧にご対応いただき、終始安心してお取引を進めることができました。素晴らしいご縁に心より感謝申し上げます。{appeal_review}今後ともよろしくお願いいたします。"
                ),
                (
                    "② 最短・1行シンプル（サクッと完了）",
                    f"スムーズで気持ちの良いお取引をありがとうございました！また機会がございましたらよろしくお願いいたします。"
                ),
                (
                    "③ 的確なご指示・レスポンス称賛",
                    f"的確なご指示と素早いレスポンスをいただき、大変スムーズに進行できました。{appeal_review}またよろしくお願いいたします。"
                ),
                (
                    "④ リピート・継続案件向け",
                    f"今回も迅速・丁寧にご対応いただき誠にありがとうございました！今後ともどうぞよろしくお願いいたします。"
                )
            ]
    elif impression == "普通":
        if is_new_t3:
            review_patterns = [
                (
                    "① 定番・丁寧感謝（初取引）",
                    f"この度は初めてのご依頼をいただきありがとうございました。終始丁寧にご対応いただき、無事にお取引を完了することができました。{appeal_review}"
                ),
                (
                    "② 最短・1行シンプル",
                    f"ご丁寧なお取引をありがとうございました。また機会がございましたらよろしくお願いいたします。"
                ),
                (
                    "③ スムーズ完了",
                    f"迅速にご確認いただき、滞りなく納品まで進めることができました。またのご縁を心よりお待ちしております。"
                )
            ]
        else:
            review_patterns = [
                (
                    "① 定番・丁寧感謝（バランス重視）",
                    f"終始丁寧にご対応いただき、無事にお取引を完了することができました。ご依頼いただき誠にありがとうございました。{appeal_review}"
                ),
                (
                    "② 最短・1行シンプル",
                    f"ご丁寧なお取引をありがとうございました。また機会がございましたらよろしくお願いいたします。"
                ),
                (
                    "③ スムーズ完了",
                    f"迅速にご確認いただき、滞りなく納品まで進めることができました。またのご縁を心よりお待ちしております。"
                )
            ]
    elif impression == "連絡途絶（返信なし・音信不通）":
        review_patterns = [
            (
                "① 定番・丁寧完了（角を立てずにクローズ）",
                f"この度は{target_project}音声編集のご依頼をいただき誠にありがとうございました。一定期間ご連絡が途絶えてしまいましたため正式納品にて完了とさせていただきましたが、データに問題等ございましたらお気軽にご連絡ください。またのご縁を心よりお待ちしております。"
            ),
            (
                "② 最短・1行シンプル（トラブル防止）",
                "ご依頼いただきありがとうございました。無事にお取引が完了いたしました。"
            ),
            (
                "③ 感謝完結（中立的）",
                f"この度はご依頼をいただきありがとうございました。また機会がございましたらよろしくお願いいたします。"
            )
        ]
    else:  # 少し時間がかかった
        review_patterns = [
            (
                "① 定番・丁寧完了（配慮・お礼）",
                f"ご丁寧にご対応いただき、無事にお取引を完了することができました。最後までお付き合いいただきありがとうございました。{appeal_review}"
            ),
            (
                "② 最短・1行シンプル",
                f"無事にお取引を完了でき安心いたしました。ご依頼いただき誠にありがとうございました。"
            ),
            (
                "③ ご調整感謝",
                f"追加のご確認やお打ち合わせにご協力いただき感謝申し上げます。また機会がございましたらよろしくお願いいたします。"
            )
        ]

    # 2. 納品メッセージ（超シンプル・短文チャット集）
    if impression == "とてもスムーズ":
        q_thanks = "迅速にご対応いただき大変助かりました！"
    elif impression == "普通":
        q_thanks = "ご丁寧にご対応いただきありがとうございました。"
    else:
        q_thanks = "ご調整いただき誠にありがとうございました。"

    if is_new_t3:
        q_msg1 = f"""{eval_hdr_short}初めましてのお取引ありがとうございました！{target_project}音声編集（MA）の納品データをお送りいたします。
ご確認のほどよろしくお願いいたします。{appeal_short}""" + sig_eval_append

        q_msg2 = f"""{eval_hdr_short}この度は初めてのご依頼をいただきありがとうございました！
{target_project}作業が完了いたしましたので、納品データをお送りいたします。

{q_thanks}ご確認よろしくお願いいたします。{appeal_short}""" + sig_eval_append

        q_msg3 = f"""{eval_hdr_short}初めましてのお取引ありがとうございました。{target_project}音声編集データを納品いたします。

仕上がりに気になる点や微調整のご希望などがございましたら、お気軽にお申し付けください。{appeal_short}""" + sig_eval_append

        q_msg4 = f"""{eval_hdr_short}この度はご依頼いただきありがとうございました。{target_project}納品データをご用意いたしました。
添付ファイル（または送付URL）よりダウンロードの上、ご確認いただけますと幸いです。

問題ございませんでしたら、検収・正式納品のお手続きへお進みください。{appeal_short}""" + sig_eval_append
    else:
        q_msg1 = f"""{eval_hdr_short}お世話になっております。{target_project}音声編集（MA）の納品データをお送りいたします。
ご確認のほどよろしくお願いいたします。{appeal_short}""" + sig_eval_append

        q_msg2 = f"""{eval_hdr_short}お世話になっております！
{target_project}作業が完了いたしましたので、納品データをお送りいたします。

{q_thanks}ご確認よろしくお願いいたします。{appeal_short}""" + sig_eval_append

        q_msg3 = f"""{eval_hdr_short}お世話になっております。{target_project}音声編集データを納品いたします。

仕上がりに気になる点や微調整のご希望などがございましたら、お気軽にお申し付けください。{appeal_short}""" + sig_eval_append

        q_msg4 = f"""{eval_hdr_short}お世話になっております。{target_project}納品データをご用意いたしました。
添付ファイル（または送付URL）よりダウンロードの上、ご確認いただけますと幸いです。

問題ございませんでしたら、検収・正式納品のお手続きへお進みください。{appeal_short}""" + sig_eval_append

    quick_delivery_patterns = [
        ("① 最短・直球（要点のみ・2行）", q_msg1),
        ("② 迅速感謝＋確認依頼（親しみやすさ）", q_msg2),
        ("③ 微調整受付付き（安心感）", q_msg3),
        ("④ ファイル受渡・検収案内（手続きスムーズ）", q_msg4)
    ]

    # 3. 連絡途絶・返信ストップ時の正式納品メッセージ（3パターン）
    unresp_greeting = "お世話になっております。" if is_new_t3 else "いつもお世話になっております。"
    unresp_p1 = f"""{eval_hdr}{unresp_greeting}
大変恐縮ですが、一定期間ご連絡がストップしておりますため、進行の都合上、本メッセージをもちまして一旦「正式な納品」とさせていただきます。

なお、納品データをご確認いただき、万が一修正や微調整のご要望などがございましたら、お取引完了後でもメッセージにて対応させていただきますのでご安心ください。

この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。
またの機会がございましたら、よろしくお願い申し上げます。""" + sig_eval_append

    unresp_p2 = f"""{eval_hdr}{unresp_greeting}
{target_project}作業完了データをお送りした後、一定期間ご返信をいただけておりませんため、制作進行およびシステム上の規定に伴い、誠に勝手ながら本メッセージをもちまして「正式な納品」の手続きとさせていただきます。

データをご確認いただき、気になる点や追加のご要望などがございましたら、クローズ後でもメッセージ等よりお気軽にお知らせください。

これまでのお取引に心より感謝申し上げます。何卒よろしくお願い申し上げます。""" + sig_eval_append

    unresp_p3 = f"""{eval_hdr_short}お世話になっております。
その後、{target_project}仕上がりデータのご確認状況はいかがでしょうか。

大変恐縮ながら、現在ご連絡がストップしておりますため、進行管理の都合上、本メッセージをもちまして一旦「正式な納品」の手続きを取らせていただきます。
（※システム上、一定時間経過後に自動的に承諾・取引完了となります）

もちろん、後日ご確認いただいた際にご不明点や微調整のご希望などがございましたら、いつでも柔軟に対応いたしますのでお気軽にご連絡くださいませ。
この度はご依頼いただき、誠にありがとうございました。""" + sig_eval_append

    unresponsive_patterns = [
        ("① 標準・アフターフォロー重視（万能・安心対応）", unresp_p1),
        ("② 規約・期日ベース（事務的・トラブル防止）", unresp_p2),
        ("③ 状況確認・リマインド兼納品（自動クローズ案内付き）", unresp_p3)
    ]

    unresponsive_reviews = [
        ("① 定番・丁寧完了（角を立てずにクローズ）", f"この度は{target_project}音声編集のご依頼をいただき誠にありがとうございました。一定期間ご連絡が途絶えてしまいましたため正式納品にて完了とさせていただきましたが、データに問題等ございましたらお気軽にご連絡ください。またのご縁を心よりお待ちしております。"),
        ("② 最短・1行シンプル（トラブル防止）", "ご依頼いただきありがとうございました。無事にお取引が完了いたしました。"),
        ("③ 感謝完結（中立的）", f"この度はご依頼をいただきありがとうございました。また機会がございましたらよろしくお願いいたします。")
    ]

    # 4. 納品メッセージ（標準版 & フォーマル版）
    if impression == "とてもスムーズ":
        if is_new_t3:
            msg_standard = f"""{eval_hdr}初めましてのお取引となりましたが、この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました！

ご指示や素材のご手配が非常に的確で、メッセージのレスポンスも迅速にしていただいたおかげで、初めてのお取引ながら終始大変安心・スムーズに作業を進行することができました。心より感謝申し上げます。

納品データについて気になる点や微調整などがございましたら、いつでもお気軽にご連絡ください。{appeal_standard}

また音声編集でお役に立てることがございましたら、いつでもお気軽にお声がけいただけますと幸いです。
今後ともどうぞよろしくお願いいたします。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}初めまして。この度は、{target_project}音声編集（MA）業務のご依頼を賜り、誠にありがとうございました。

ご指示や素材のご手配を迅速にいただき、円滑に作業を進行することができましたこと、深く感謝申し上げます。
納品データを添付いたしましたので、ご査収のほどよろしくお願い申し上げます。
修正や追加のご要望がございましたら、迅速に対応いたしますので何なりとお申し付けください。{appeal_formal}

今後とも何卒よろしくお願い申し上げます。""" + sig_eval_append
        else:
            msg_standard = f"""{eval_hdr}いつもお世話になっております。
この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました！

ご指示や素材のご手配が非常に的確で、メッセージのレスポンスも迅速にしていただいたおかげで、終始大変スムーズに作業を進行することができました。心より感謝申し上げます。

納品データについて気になる点や微調整などがございましたら、いつでもお気軽にご連絡ください。{appeal_standard}

今後ともどうぞよろしくお願いいたします。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}いつもお世話になっております。
この度は、{target_project}音声編集（MA）業務のご依頼を賜り、誠にありがとうございました。

ご指示や素材のご手配を迅速にいただき、円滑に作業を進行することができましたこと、深く感謝申し上げます。
納品データを添付いたしましたので、ご査収のほどよろしくお願い申し上げます。
修正や追加のご要望がございましたら、迅速に対応いたしますので何なりとお申し付けください。{appeal_formal}

今後とも何卒よろしくお願い申し上げます。""" + sig_eval_append

    elif impression == "普通":
        if is_new_t3:
            msg_standard = f"""{eval_hdr}初めましてのお取引となりましたが、この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。

ご丁寧にご対応いただき、無事に納品完了まで進めることができました。
今回の仕上がりが今後の制作のお役に立てておりましたら幸いです。

納品データのご確認で何かございましたら、お申し付けください。{appeal_standard}

また機会がございましたら、どうぞよろしくお願い申し上げます。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}初めまして。この度は、{target_project}音声編集（MA）業務のご依頼を賜り、心より御礼申し上げます。

ご丁寧なご連携をいただき、無事に納品工程を完了することができました。
仕上がりデータをご確認いただき、不都合な点などがございましたらご連絡いただけますと幸いです。{appeal_formal}

今後ともご愛顧のほど、よろしくお願い申し上げます。""" + sig_eval_append
        else:
            msg_standard = f"""{eval_hdr}いつもお世話になっております。
この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。

ご丁寧にご対応いただき、無事に納品完了まで進めることができました。
今回の仕上がりが今後の制作のお役に立てておりましたら幸いです。

納品データのご確認で何かございましたら、お申し付けください。{appeal_standard}

また機会がございましたら、どうぞよろしくお願い申し上げます。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}いつもお世話になっております。
この度は、{target_project}音声編集（MA）業務のご依頼を賜り、心より御礼申し上げます。

ご丁寧なご連携をいただき、無事に納品工程を完了することができました。
仕上がりデータをご確認いただき、不都合な点などがございましたらご連絡いただけますと幸いです。{appeal_formal}

今後ともご愛顧のほど、よろしくお願い申し上げます。""" + sig_eval_append

    elif impression == "連絡途絶（返信なし・音信不通）":
        msg_standard = unresp_p1

        msg_formal = f"""{eval_hdr}拝啓
貴社におかれましては、ますますご清栄のこととお慶び申し上げます。
この度は{target_project}音声編集（MA）業務のご依頼を賜り、誠にありがとうございました。

作業完了データのご案内後、一定期間ご返信をいただけておりませんため、制作進行管理および規定の都合上、誠に恐縮ながら本メッセージをもちまして「正式な納品」の手続きとさせていただきます。

仕上がりデータをご確認いただき、万が一不都合な点や追加のご要望などがございましたら、完了後でも柔軟に対応いたしますので何なりとお申し付けくださいませ。

これまでのお取引に心より感謝申し上げます。今後とも何卒よろしくお願い申し上げます。
敬具""" + sig_eval_append

    else:  # 少し時間がかかった
        if is_new_t3:
            msg_standard = f"""{eval_hdr}初めましてのお取引となりましたが、この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。

追加のご調整やご確認などを経て、無事に納品完了まで進めることができ安心いたしました。最後まで丁寧にお付き合いいただき、誠にありがとうございました。

今回の音声データがお役に立ちましたら幸いでございます。{appeal_standard}

またの機会がございましたら、よろしくお願い申し上げます。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}拝啓
貴社におかれましては、ますますご清栄のこととお慶び申し上げます。
この度は{target_project}音声編集（MA）のご依頼を賜り、誠にありがとうございました。

仕様の確認および追加調整にお時間を頂戴いたしましたが、無事に納品データを仕上げることができ安心いたしました。最後まで丁寧にお付き合いいただき厚く御礼申し上げます。
添付データのご確認をよろしくお願い申し上げます。{appeal_formal}

またの機会がございましたら、何卒よろしくお願い申し上げます。
敬具""" + sig_eval_append
        else:
            msg_standard = f"""{eval_hdr}いつもお世話になっております。
この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。

追加のご調整やご確認などを経て、無事に納品完了まで進めることができ安心いたしました。最後まで丁寧にお付き合いいただき、誠にありがとうございました。

今回の音声データがお役に立ちましたら幸いでございます。{appeal_standard}

またの機会がございましたら、よろしくお願い申し上げます。""" + sig_eval_append

            msg_formal = f"""{eval_hdr}拝啓
貴社におかれましては、ますますご清栄のこととお慶び申し上げます。
この度は{target_project}音声編集（MA）のご依頼をいただき、誠にありがとうございました。

仕様の確認および追加調整にお時間を頂戴いたしましたが、無事に納品データを仕上げることができ安心いたしました。最後まで丁寧にお付き合いいただき厚く御礼申し上げます。
添付データのご確認をよろしくお願い申し上げます。{appeal_formal}

またの機会がございましたら、何卒よろしくお願い申し上げます。
敬具""" + sig_eval_append

    # --- STEP 2: コメント・メッセージの選択とコピー（全幅） ---
    st.markdown("""
    <div class="section-title" style="margin-top: 20px;">
        <span class="step-badge step-badge-teal">STEP 2</span>
        <span>納品・評価コメントのコピー</span>
    </div>
    <div class="copy-tip">
        💡 各カード右上の <b>📋（コピーアイコン）</b> をクリックすると、一瞬でクリップボードにコピーできます。
    </div>
    """, unsafe_allow_html=True)

    main_tab1, main_tab2, main_tab3 = st.tabs([
        "📦 納品メッセージ（通常）",
        "⏳ 連絡途絶時の正式納品（3パターン）",
        "⭐ 取引評価コメント（相手レビュー欄用）"
    ])

    with main_tab1:
        st.markdown("##### 📦 通常の納品メッセージ（トークルーム・チャット送信用）")
        delivery_style = st.radio(
            "形式・トーンを選択してください：",
            [
                "⚡ 超シンプル集（チャット・即答用 4選）",
                "📝 標準版（バランス・丁寧）",
                "👔 フォーマル版（ビジネス・企業向け）"
            ],
            horizontal=True,
            key="t3_delivery_style"
        )
        if delivery_style == "⚡ 超シンプル集（チャット・即答用 4選）":
            st.caption("💡 チャットや要点のみの送付に最適です。各カード右上の 📋 からワンクリックでコピーできます。")
            for title, q_text in quick_delivery_patterns:
                with st.container(border=True):
                    st.markdown(f"**{title}**")
                    st.code(q_text, language="markdown")
        elif delivery_style == "📝 標準版（バランス・丁寧）":
            st.caption("💡 丁寧さと親しみやすさを両立した標準的な納品メッセージです。")
            st.code(msg_standard, language="markdown")
            with st.expander("✏️ テキストを直接編集したい場合"):
                st.text_area("編集用", value=msg_standard, height=250, key="edit_ev_std")
        else:
            st.caption("💡 企業・法人クライアント向けのフォーマルな挨拶文付き納品メッセージです。")
            st.code(msg_formal, language="markdown")
            with st.expander("✏️ テキストを直接編集したい場合"):
                st.text_area("編集用", value=msg_formal, height=280, key="edit_ev_formal")

    with main_tab2:
        st.markdown("##### ⏳ 連絡途絶・返信ストップ時の正式納品メッセージ（厳選3パターン）")
        st.caption("💡 一定期間連絡が取れなくなったクライアントに対し、進行管理や自動クローズ（正式な納品）を行うためのメッセージです。状況や相手に合わせて右上の 📋 からワンクリックでコピーできます。")
        for title, unresp_text in unresponsive_patterns:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.code(unresp_text, language="markdown")

        with st.expander("ℹ️ 取引クローズ後の評価コメント例（レビュー欄用）"):
            st.caption("💡 ココナラやクラウドソーシング等で自動クローズ後、相手への評価入力が必要な場合にご活用ください。")
            for r_title, r_text in unresponsive_reviews:
                st.markdown(f"**{r_title}**")
                st.code(r_text, language="text")

    with main_tab3:
        st.markdown("##### ⭐ プラットフォーム評価欄用（レビュー短文・厳選パターン）")
        st.caption("💡 ココナラ・ランサーズ等の取引完了時の評価入力欄に最適です。各カード右上の 📋 からワンクリックでコピーできます。")
        for title, rev_text in review_patterns:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.code(rev_text, language="text")
