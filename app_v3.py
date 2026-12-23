import streamlit as st
import pandas as pd
import plotly.express as px
import firebase_admin
from firebase_admin import credentials, firestore
import os
import math
import random
import base64
import html
from datetime import datetime, timezone, timedelta

st.set_page_config(page_title="BizGame Ver.3 シミュレーター", layout="wide")

JST = timezone(timedelta(hours=9))
ALL_TEAM_NAMES = [f"Team {chr(65+i)}" for i in range(12)]  # Team A to L

# R&D デフォルト確率（失敗 0倍 / 大成功 3倍 / 残りが通常成功 1倍）
DEFAULT_RD_FAIL_RATES = {'gen': 0.10, 'mid': 0.25, 'adv': 0.45}
DEFAULT_RD_GREAT_RATES = {'gen': 0.05, 'mid': 0.15, 'adv': 0.25}
RD_GREAT_MULTIPLIER = 3.0

# 前期市場シェアの維持率（ブランド・顧客維持効果）デフォルト値
DEFAULT_SHARE_CARRYOVER_RATES = {'gen': 0.10, 'mid': 0.20, 'adv': 0.30}

# 企業価値算定の資本コスト（株主期待収益率 10%）
DEFAULT_COST_OF_EQUITY = 0.10

# 借入金の上限（デフォルト 1,000,000 千円 ＝ 10億円）
DEFAULT_MAX_DEBT_LIMIT = 1000000

# 市場パラメータのフォールバック既定値（DBキー欠損時の防御用）
DEFAULT_MARKET_PARAMS = {
    'base_interest_rate': 0.05,
    'tax_rate': 0.40,
    'max_debt_limit': DEFAULT_MAX_DEBT_LIMIT,
    'gen_total_demand': 18000, 'gen_bottleneck_factor': 1.0,
    'gen_mat_price': 5, 'gen_base_salary': 2000, 'gen_hiring_cost': 1000, 'gen_firing_cost': 1500,
    'gen_inventory_cost_rate': 0.10, 'gen_dumping_limit': 15, 'gen_high_price_limit': 100,
    'mid_total_demand': 12000, 'mid_bottleneck_factor': 1.0,
    'mid_mat_price': 12, 'mid_base_salary': 3000, 'mid_hiring_cost': 1500, 'mid_firing_cost': 2000,
    'mid_inventory_cost_rate': 0.15, 'mid_dumping_limit': 30, 'mid_high_price_limit': 200,
    'adv_total_demand': 8000, 'adv_bottleneck_factor': 1.0,
    'adv_mat_price': 20, 'adv_base_salary': 5000, 'adv_hiring_cost': 2500, 'adv_firing_cost': 3500,
    'adv_inventory_cost_rate': 0.20, 'adv_dumping_limit': 50, 'adv_high_price_limit': 300,
}

# セグメント別詳細一覧の2行ヘッダ定義
SEG_HEADER_2LINE = {
    "チーム": "チーム",
    "セグメント": "セグメント",
    "販売単価": "販売単価<br>(千円)",
    "販売数量": "販売数量<br>(個)",
    "市場シェア": "市場シェア<br>(%)",
    "売上高": "売上高<br>(千円)",
    "売上原価": "売上原価<br>(千円)",
    "広告費": "広告費<br>(千円)",
    "研究開発費": "研究開発費<br>(千円)",
    "R&D結果": "R&D<br>判定結果",
    "無形資産加算額": "無形資産<br>加算額",
    "セグメント利益": "セグメント<br>利益",
    "期首材料棚卸高": "期首材料<br>棚卸高",
    "当期材料仕入高": "当期材料<br>仕入高",
    "期末材料棚卸高(評価損前)": "期末材料<br>(評価損前)",
    "当期材料費": "当期<br>材料費",
    "当期労務費": "当期<br>労務費",
    "減価償却費": "減価<br>償却費",
    "材料評価損(原価算入)": "材料評価損<br>(原価算入)",
    "当期製品製造原価": "当期製品<br>製造原価",
    "遊休製造費用(原価直課)": "遊休製造費<br>(原価直課)",
    "期首材料在庫数量": "期首材料<br>在庫数",
    "当期材料仕入数量": "当期材料<br>仕入数",
    "期末材料在庫数量": "期末材料<br>在庫数",
    "期末材料在庫金額": "期末材料<br>在庫金額",
    "期首製品在庫数量": "期首製品<br>在庫数",
    "当期製品完成数量": "当期製品<br>完成数",
    "期末製品在庫数量": "期末製品<br>在庫数",
    "期末製品在庫金額": "期末製品<br>在庫金額",
    "製品評価損(P/L計上)": "製品評価損<br>(P/L計上)",
    "当期完成品製造単価": "当期完成品<br>製造単価",
    "期末無形資産": "期末<br>無形資産"
}

# =============================================================================
# ▼ Firebase初期化（スレッドセーフ＆クラウドSecrets対応）
# =============================================================================
@st.cache_resource
def get_firestore_client():
    if not firebase_admin._apps:
        if os.path.exists("firebase_key.json"):
            cred = credentials.Certificate("firebase_key.json")
            firebase_admin.initialize_app(cred)
        else:
            try:
                firebase_secrets = dict(st.secrets["firebase"])
                if "private_key" in firebase_secrets and isinstance(firebase_secrets["private_key"], str):
                    firebase_secrets["private_key"] = firebase_secrets["private_key"].replace("\\n", "\n")
                cred = credentials.Certificate(firebase_secrets)
                firebase_admin.initialize_app(cred)
            except Exception as e:
                raise RuntimeError(f"Firebase認証情報の読み込みに失敗しました: {e}")
    return firestore.client()

try:
    db = get_firestore_client()
except Exception as err:
    st.error(f"【認証エラー】Firebaseに接続できません。鍵ファイルまたはSecrets設定を確認してください。\n詳細: {err}")
    st.stop()

# =============================================================================
# ▼ 汎用ヘルパー・データ取得関数
# =============================================================================
def now_jst_str():
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")

def clamp(val, low, high):
    return max(low, min(high, val))

def safe_float(val, default=0.0):
    try:
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return float(default)
        return float(val)
    except (TypeError, ValueError):
        return float(default)

def safe_int(val, default=0):
    try:
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return int(default)
        return int(val)
    except (TypeError, ValueError):
        return int(default)

def get_admin_password():
    """Secretsにadmin_passwordがあれば優先し、なければローカル用既定値を使用"""
    try:
        if "admin_password" in st.secrets:
            return str(st.secrets["admin_password"])
    except Exception:
        pass
    return "0234"

def m_param(m_data, key):
    return m_data.get(key, DEFAULT_MARKET_PARAMS.get(key, 0))

def get_market_state():
    doc = db.collection('market_state').document('current').get()
    return doc.to_dict() if doc.exists else None

def get_active_team_names(market):
    configured = market.get('active_teams')
    if isinstance(configured, list) and len(configured) > 0:
        return [t for t in ALL_TEAM_NAMES if t in configured]
    return list(ALL_TEAM_NAMES)

def get_rd_fail_rate(market, seg):
    return clamp(safe_float(market.get(f'{seg}_rd_fail_rate'), DEFAULT_RD_FAIL_RATES[seg]), 0.0, 1.0)

def get_rd_great_rate(market, seg):
    return clamp(safe_float(market.get(f'{seg}_rd_great_rate'), DEFAULT_RD_GREAT_RATES[seg]), 0.0, 1.0)

def get_share_carryover_rate(market, seg):
    return clamp(safe_float(market.get(f'{seg}_share_carryover_rate'), DEFAULT_SHARE_CARRYOVER_RATES[seg]), 0.0, 0.80)

def get_cost_of_equity(market):
    return clamp(safe_float(market.get('cost_of_equity'), DEFAULT_COST_OF_EQUITY), 0.01, 0.50)

def get_max_debt_limit(market):
    return max(0, safe_int(market.get('max_debt_limit', DEFAULT_MAX_DEBT_LIMIT), DEFAULT_MAX_DEBT_LIMIT))

def get_team_data(team_name):
    doc = db.collection('teams').document(team_name).get()
    return doc.to_dict() if doc.exists else None

def get_all_teams(active_team_names):
    docs = db.collection('teams').stream()
    all_teams = {doc.id: doc.to_dict() for doc in docs if doc.exists and doc.to_dict() is not None}
    return {k: v for k, v in all_teams.items() if k in active_team_names}

def format_team_label(t_name, t_data):
    """会社名が登録されていれば 'Team A (会社名)' 形式で返す（ランキング・推移用）"""
    comp = str((t_data or {}).get('company_name', '')).strip()
    return f"{t_name} ({comp})" if comp else t_name

def get_team_members(t_data):
    """社員1〜社員5のリスト（長さ5）を返す"""
    raw = (t_data or {}).get('members', [])
    if not isinstance(raw, list):
        raw = []
    padded = [str(m).strip() for m in raw[:5]]
    while len(padded) < 5:
        padded.append("")
    return padded

def is_submitted_for_turn(t_data, current_turn):
    """現在の期に対して正式に提出済みか判定（旧データ互換あり）"""
    if not t_data or not t_data.get('decision_submitted', False):
        return False
    d_turn = t_data.get('decision_turn')
    return (d_turn is None) or (d_turn == current_turn)

def format_rd_status(res, seg):
    """履歴からR&D判定結果のラベルと加算額を取得（旧データ互換あり）"""
    rd_exp = safe_float(res.get(f'{seg}_rd_exp', 0))
    status = res.get(f'{seg}_rd_status')
    if status == 'great_success':
        return "🌟 大成功 (3倍)", safe_float(res.get(f'{seg}_rd_effective'), rd_exp * RD_GREAT_MULTIPLIER)
    elif status == 'success':
        return "✅ 成功", safe_float(res.get(f'{seg}_rd_effective'), rd_exp)
    elif status == 'fail':
        return "💥 失敗", 0.0
    elif status == 'none':
        return "➖ 未実施", 0.0
    if rd_exp > 0:
        return "✅ 成功", rd_exp
    return "➖ 未実施", 0.0

def get_bs_snapshot(t_data, res, is_latest):
    """履歴からB/Sスナップショットを取得（旧データの場合は直近期のみ現在値で補完）"""
    if 'end_cash' in res:
        cash = safe_float(res.get('end_cash', 0))
        mat_inv = safe_float(res.get('end_mat_inv', 0))
        prod_inv = safe_float(res.get('end_prod_inv', 0))
        debt = safe_float(res.get('end_debt', 0))
        em_debt = safe_float(res.get('end_emergency_debt', 0))
        capital = safe_float(res.get('end_capital', 100000))
        re = safe_float(res.get('end_retained_earnings', 0))
    elif is_latest:
        cash = safe_float(t_data.get('cash', 0))
        mat_inv = sum(safe_float(t_data.get(f'{s}_mat_inventory_value', 0)) for s in ['gen', 'mid', 'adv'])
        prod_inv = sum(safe_float(t_data.get(f'{s}_prod_inventory_value', 0)) for s in ['gen', 'mid', 'adv'])
        debt = safe_float(t_data.get('debt', 0))
        em_debt = safe_float(t_data.get('emergency_debt', 0))
        capital = safe_float(t_data.get('capital', 100000))
        re = safe_float(t_data.get('retained_earnings', 0))
    else:
        cash = 0.0
        mat_inv = 0.0
        prod_inv = 0.0
        debt = 0.0
        em_debt = 0.0
        capital = safe_float(t_data.get('capital', 100000))
        re = safe_float(res.get('end_retained_earnings', 0))

    equip_val = safe_float(res.get('total_equip_value', 0))
    total_assets = safe_float(res.get('total_assets'), cash + mat_inv + prod_inv + equip_val)
    return {
        'cash': cash, 'mat_inv': mat_inv, 'prod_inv': prod_inv, 'equip_val': equip_val,
        'total_assets': total_assets, 'debt': debt, 'em_debt': em_debt,
        'total_liab': debt + em_debt, 'capital': capital, 're': re, 'net_assets': capital + re
    }

def get_valuation_metrics(t_data, res, is_latest):
    """履歴から企業価値（株主資本価値）の内訳を取得（旧データ互換あり）"""
    bs = get_bs_snapshot(t_data, res, is_latest)
    net_assets = bs['net_assets']
    total_intangible = safe_float(
        res.get('total_intangible_end'),
        sum(safe_float(res.get(f'{s}_intangible_end', 0)) for s in ['gen', 'mid', 'adv'])
    )
    adj_net_assets = safe_float(res.get('end_adj_net_assets'), net_assets + total_intangible)
    goodwill = safe_float(res.get('goodwill_value', 0.0))
    corp_value = safe_float(res.get('corporate_value'), adj_net_assets + goodwill)
    adj_roe = safe_float(res.get('adj_roe'), safe_float(res.get('roe', 0.0)))
    return {
        'net_assets': net_assets,
        'total_intangible': total_intangible,
        'adj_net_assets': adj_net_assets,
        'goodwill': goodwill,
        'corporate_value': corp_value,
        'adj_net_income': safe_float(res.get('adj_net_income'), safe_float(res.get('net_income', 0.0))),
        'adj_roe': adj_roe,
        'delta_roe': safe_float(res.get('delta_roe', 0.0)),
        'proj_net_assets_3y': safe_float(res.get('proj_net_assets_3y'), adj_net_assets),
        'cost_of_equity': safe_float(res.get('cost_of_equity'), DEFAULT_COST_OF_EQUITY)
    }

# =============================================================================
# ▼ 財務諸表のフォーマット & 赤字ハイライト用スタイル関数
# =============================================================================
RED_BOLD_CSS = "color: #DC2626; font-weight: bold;"

def fmt_int_clean(val):
    """-0 表示を防ぐ整数カンマフォーマット"""
    v = safe_float(val, 0.0)
    if abs(v) < 0.5:
        v = 0.0
    return f"{v:,.0f}"

def style_single_pl(df):
    """個別P/L：当期純利益がマイナスの場合に赤字強調"""
    def _highlight(row):
        val = safe_float(row["金額 (千円)"], 0.0)
        if row["科目"] == "当期純利益" and val <= -0.5:
            return ["", RED_BOLD_CSS]
        return ["", ""]
    return df.style.format({"金額 (千円)": fmt_int_clean}).apply(_highlight, axis=1)

def style_single_bs(df):
    """個別B/S：現預金がマイナス、または緊急借入金が発生している場合に赤字強調"""
    def _highlight(row):
        val = safe_float(row["金額 (千円)"], 0.0)
        if row["科目"] == "現預金" and val <= -0.5:
            return ["", RED_BOLD_CSS]
        if row["科目"] == "緊急借入金 (20%)" and val >= 0.5:
            return ["", RED_BOLD_CSS]
        return ["", ""]
    return df.style.format({"金額 (千円)": fmt_int_clean}).apply(_highlight, axis=1)

def style_all_pl(df):
    """全チームP/L一覧：当期純利益がマイナスのセルを赤字強調"""
    def _highlight_col(col):
        if col.name == "当期純利益":
            return [RED_BOLD_CSS if safe_float(v, 0.0) <= -0.5 else "" for v in col]
        return ["" for _ in col]
    return df.style.format({c: fmt_int_clean for c in df.columns if c != "チーム"}).apply(_highlight_col, axis=0)

def style_all_bs(df):
    """全チームB/S一覧：現預金がマイナス、または緊急借入金が発生しているセルを赤字強調"""
    def _highlight_col(col):
        if col.name == "現預金":
            return [RED_BOLD_CSS if safe_float(v, 0.0) <= -0.5 else "" for v in col]
        if col.name == "緊急借入金":
            return [RED_BOLD_CSS if safe_float(v, 0.0) >= 0.5 else "" for v in col]
        return ["" for _ in col]
    return df.style.format({c: fmt_int_clean for c in df.columns if c != "チーム"}).apply(_highlight_col, axis=0)

def render_segment_sticky_table(df_seg):
    """セグメント別詳細一覧：2行ヘッダ＋縦横スクロール固定（チーム・セグメント列＆ヘッダ行）"""
    css = (
        "<style>"
        ".seg-table-wrap {"
        "  max-height: 540px;"
        "  overflow: auto;"
        "  border: 1px solid #cbd5e1;"
        "  border-radius: 10px;"
        "  background: #ffffff;"
        "  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);"
        "}"
        ".seg-sticky-table {"
        "  border-collapse: separate;"
        "  border-spacing: 0;"
        "  width: max-content;"
        "  min-width: 100%;"
        "  font-size: 13px;"
        "  color: #0f172a;"
        "  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Hiragino Sans', 'Meiryo', sans-serif;"
        "}"
        ".seg-sticky-table th, .seg-sticky-table td {"
        "  padding: 7px 10px;"
        "  border-bottom: 1px solid #e2e8f0;"
        "  border-right: 1px solid #e2e8f0;"
        "  white-space: nowrap;"
        "  box-sizing: border-box;"
        "}"
        ".seg-sticky-table thead th {"
        "  position: sticky;"
        "  top: 0;"
        "  z-index: 3;"
        "  background: #1e293b;"
        "  color: #f8fafc;"
        "  font-weight: 600;"
        "  text-align: center;"
        "  line-height: 1.32;"
        "  vertical-align: middle;"
        "  border-bottom: 2px solid #0f172a;"
        "  border-right: 1px solid #334155;"
        "}"
        ".seg-sticky-table td.num { text-align: right; font-variant-numeric: tabular-nums; }"
        ".seg-sticky-table td.txt { text-align: center; }"
        ".seg-sticky-table td.neg { color: #dc2626; font-weight: 700; }"
        ".seg-sticky-table tbody tr:nth-child(even) td { background: #f8fafc; }"
        ".seg-sticky-table tbody tr:nth-child(odd) td { background: #ffffff; }"
        ".seg-sticky-table tbody tr:hover td { background: #eff6ff; }"
        # 1列目（チーム）固定
        ".seg-sticky-table th.col-fix-1, .seg-sticky-table td.col-fix-1 {"
        "  position: sticky;"
        "  left: 0;"
        "  width: 84px;"
        "  min-width: 84px;"
        "  max-width: 84px;"
        "  text-align: left;"
        "  font-weight: 700;"
        "}"
        ".seg-sticky-table td.col-fix-1 { z-index: 2; background: #f1f5f9; }"
        ".seg-sticky-table tbody tr:nth-child(even) td.col-fix-1 { background: #e8eef5; }"
        ".seg-sticky-table tbody tr:hover td.col-fix-1 { background: #dbeafe; }"
        ".seg-sticky-table thead th.col-fix-1 { z-index: 5; text-align: center; }"
        # 2列目（セグメント）固定
        ".seg-sticky-table th.col-fix-2, .seg-sticky-table td.col-fix-2 {"
        "  position: sticky;"
        "  left: 84px;"
        "  width: 76px;"
        "  min-width: 76px;"
        "  max-width: 76px;"
        "  text-align: center;"
        "  font-weight: 600;"
        "  border-right: 2px solid #94a3b8;"
        "  box-shadow: 2px 0 4px rgba(15, 23, 42, 0.08);"
        "}"
        ".seg-sticky-table td.col-fix-2 { z-index: 2; background: #f1f5f9; }"
        ".seg-sticky-table tbody tr:nth-child(even) td.col-fix-2 { background: #e8eef5; }"
        ".seg-sticky-table tbody tr:hover td.col-fix-2 { background: #dbeafe; }"
        ".seg-sticky-table thead th.col-fix-2 { z-index: 5; border-right: 2px solid #64748b; }"
        "</style>"
    )

    cols = list(df_seg.columns)
    thead_cells = []
    for idx, c in enumerate(cols):
        label_html = SEG_HEADER_2LINE.get(c, html.escape(str(c)))
        cls = "col-fix-1" if idx == 0 else ("col-fix-2" if idx == 1 else "")
        cls_attr = f' class="{cls}"' if cls else ""
        thead_cells.append(f"<th{cls_attr}>{label_html}</th>")

    tbody_rows = []
    for _, row in df_seg.iterrows():
        tds = []
        for idx, c in enumerate(cols):
            val = row[c]
            if idx == 0:
                tds.append(f'<td class="col-fix-1">{html.escape(str(val))}</td>')
            elif idx == 1:
                tds.append(f'<td class="col-fix-2">{html.escape(str(val))}</td>')
            elif c == "R&D結果":
                tds.append(f'<td class="txt">{html.escape(str(val))}</td>')
            elif c == "市場シェア":
                tds.append(f'<td class="num">{safe_float(val):.1f}%</td>')
            elif c == "当期完成品製造単価":
                tds.append(f'<td class="num">{safe_float(val):,.1f}</td>')
            else:
                v_num = safe_float(val, 0.0)
                neg_cls = " neg" if (c == "セグメント利益" and v_num <= -0.5) else ""
                tds.append(f'<td class="num{neg_cls}">{fmt_int_clean(v_num)}</td>')
        tbody_rows.append("<tr>" + "".join(tds) + "</tr>")

    table_html = (
        css
        + '<div class="seg-table-wrap"><table class="seg-sticky-table">'
        + "<thead><tr>" + "".join(thead_cells) + "</tr></thead>"
        + "<tbody>" + "".join(tbody_rows) + "</tbody>"
        + "</table></div>"
    )
    st.markdown(table_html, unsafe_allow_html=True)

def reset_game_data(keep_profiles=False):
    """全12チームと市場状態を第1期の初期状態へリセット（PINと市場環境設定は保持）"""
    m_doc = db.collection('market_state').document('current').get()
    current_session_id = safe_int((m_doc.to_dict() or {}).get('game_session_id', 1), 1) if m_doc.exists else 1

    existing_docs = {doc.id: doc.to_dict() for doc in db.collection('teams').stream() if doc.exists}
    batch = db.batch()
    ts = now_jst_str()

    for idx, t_name in enumerate(ALL_TEAM_NAMES):
        old = existing_docs.get(t_name, {}) or {}
        pin = old.get('pin', f"{1001 + idx}")
        company_name = old.get('company_name', '') if keep_profiles else ''
        members = get_team_members(old) if keep_profiles else ["", "", "", "", ""]

        reset_doc = {
            'pin': pin,
            'company_name': company_name,
            'members': members,
            'cash': 100000.0,
            'capital': 100000.0,
            'retained_earnings': 0.0,
            'debt': 0.0,
            'emergency_debt': 0.0,
            'corporate_value': 100000.0,
            'decision_submitted': False,
            'decision_turn': 1,
            'decision_version': 0,
            'decision_updated_at': ts,
            'current_decision': {},
            'history': {}
        }
        for seg in ['gen', 'mid', 'adv']:
            reset_doc[f'{seg}_engineers'] = 0
            reset_doc[f'{seg}_equipment_list'] = []
            reset_doc[f'{seg}_mat_inventory_qty'] = 0
            reset_doc[f'{seg}_mat_inventory_value'] = 0.0
            reset_doc[f'{seg}_prod_inventory_qty'] = 0
            reset_doc[f'{seg}_prod_inventory_value'] = 0.0
            reset_doc[f'{seg}_intangible'] = 0.0
            reset_doc[f'{seg}_prev_share'] = 0.0

        batch.set(db.collection('teams').document(t_name), reset_doc)

    batch.update(db.collection('market_state').document('current'), {
        'turn': 1,
        'submission_locked': False,
        'game_session_id': current_session_id + 1
    })
    batch.commit()

@st.cache_data
def load_hero_banner_base64():
    """hero_banner画像をBase64データURIとして読み込む"""
    for img_name, mime in [
        ("hero_banner.png", "image/png"),
        ("hero_banner.jpg", "image/jpeg"),
        ("hero_banner.jpeg", "image/jpeg")
    ]:
        if os.path.exists(img_name):
            with open(img_name, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("utf-8")
            return f"data:{mime};base64,{encoded}"
    return None

def render_login_banner(message):
    """高級感のあるオープニング・ヒーロー画面（フル背景＋ガラス調オーバーレイカード）"""
    bg_uri = load_hero_banner_base64()
    if bg_uri:
        bg_css = (
            f"background-image: linear-gradient(135deg, rgba(7, 15, 32, 0.84) 0%, "
            f"rgba(11, 27, 56, 0.62) 55%, rgba(7, 15, 32, 0.88) 100%), url('{bg_uri}');"
            "background-size: cover; background-position: center;"
        )
    else:
        bg_css = "background: linear-gradient(135deg, #071126 0%, #102549 55%, #08152d 100%);"

    html_banner = f"""
    <style>
        .bizgame-hero {{
            {bg_css}
            border-radius: 18px;
            padding: 54px 44px;
            margin-bottom: 24px;
            color: #F8FAFC;
            border: 1px solid rgba(148, 163, 184, 0.28);
            box-shadow: 0 22px 50px rgba(2, 6, 23, 0.45);
            position: relative;
            overflow: hidden;
        }}
        .bizgame-badge {{
            display: inline-block;
            padding: 5px 14px;
            border-radius: 999px;
            background: rgba(56, 189, 248, 0.16);
            border: 1px solid rgba(56, 189, 248, 0.45);
            color: #7DD3FC;
            font-size: 0.78rem;
            font-weight: 600;
            letter-spacing: 0.12em;
            text-transform: uppercase;
            margin-bottom: 18px;
        }}
        .bizgame-title {{
            font-size: 2.35rem;
            font-weight: 800;
            letter-spacing: 0.02em;
            line-height: 1.25;
            margin: 0 0 12px 0;
            color: #FFFFFF;
            text-shadow: 0 2px 14px rgba(0, 0, 0, 0.55);
        }}
        .bizgame-sub {{
            font-size: 1.03rem;
            color: #CBD5E1;
            max-width: 760px;
            line-height: 1.7;
            margin: 0 0 28px 0;
        }}
        .bizgame-cards {{
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 16px;
            margin-top: 8px;
        }}
        .bizgame-card {{
            background: rgba(15, 23, 42, 0.62);
            backdrop-filter: blur(10px);
            -webkit-backdrop-filter: blur(10px);
            border: 1px solid rgba(148, 163, 184, 0.24);
            border-radius: 12px;
            padding: 16px 18px;
        }}
        .bizgame-card-title {{
            font-size: 0.96rem;
            font-weight: 700;
            color: #F8FAFC;
            margin-bottom: 6px;
        }}
        .bizgame-card-desc {{
            font-size: 0.84rem;
            color: #CBD5E1;
            line-height: 1.5;
        }}
        .bizgame-footer-note {{
            margin-top: 26px;
            padding: 12px 16px;
            border-radius: 10px;
            background: rgba(15, 23, 42, 0.72);
            border-left: 4px solid #38BDF8;
            color: #E2E8F0;
            font-size: 0.92rem;
        }}
        @media (max-width: 768px) {{
            .bizgame-hero {{ padding: 32px 22px; }}
            .bizgame-title {{ font-size: 1.65rem; }}
            .bizgame-cards {{ grid-template-columns: 1fr; }}
        }}
    </style>
    <div class="bizgame-hero">
        <div class="bizgame-badge">Semiconductor Management Simulation &bull; Ver.3</div>
        <h1 class="bizgame-title">BizGame Ver.3<br>半導体メーカー経営シミュレーション</h1>
        <p class="bizgame-sub">
            初期資本金 100,000 千円（1億円）を元手に、汎用・中間・先端の3つの半導体市場で設備投資・人材採用・研究開発・価格戦略を展開。財務諸表と競合インテリジェンスを読み解き、<strong>企業価値（株主資本価値）</strong>の最大化を競います。
        </p>
        <div class="bizgame-cards">
            <div class="bizgame-card">
                <div class="bizgame-card-title">📦 汎用品 (Generic)</div>
                <div class="bizgame-card-desc">価格競争が主戦場のボリュームゾーン。効率的な生産とコスト管理が利益を生む。</div>
            </div>
            <div class="bizgame-card">
                <div class="bizgame-card-title">🚙 中間品 (Middle)</div>
                <div class="bizgame-card-desc">車載・産業向けのバランス市場。価格・広告・技術力・顧客維持の総合力が試される。</div>
            </div>
            <div class="bizgame-card">
                <div class="bizgame-card-title">🚀 先端品 (Advanced)</div>
                <div class="bizgame-card-desc">次世代AIチップの高付加価値領域。ハイリスクなR&amp;D投資とブランド維持が鍵。</div>
            </div>
        </div>
        <div class="bizgame-footer-note">{message}</div>
    </div>
    """
    st.markdown(html_banner, unsafe_allow_html=True)

def render_team_roster(active_teams_list, all_teams_data):
    """参加チーム・会社名・社員名簿一覧の共通表示コンポーネント"""
    roster_rows = []
    for t_name in active_teams_list:
        td = (all_teams_data or {}).get(t_name, {})
        mems = get_team_members(td)
        roster_rows.append({
            "チーム": t_name,
            "会社名": str(td.get('company_name', '')).strip() or "（未登録）",
            "社員1": mems[0],
            "社員2": mems[1],
            "社員3": mems[2],
            "社員4": mems[3],
            "社員5": mems[4]
        })
    st.dataframe(pd.DataFrame(roster_rows), use_container_width=True, hide_index=True)

def render_rule_guide(market):
    """公式ルールガイド（メイン画面タブ表示用・市場設定と動的連動）"""
    gen_fail_pct = int(round(get_rd_fail_rate(market, 'gen') * 100))
    mid_fail_pct = int(round(get_rd_fail_rate(market, 'mid') * 100))
    adv_fail_pct = int(round(get_rd_fail_rate(market, 'adv') * 100))

    gen_great_pct = int(round(get_rd_great_rate(market, 'gen') * 100))
    mid_great_pct = int(round(get_rd_great_rate(market, 'mid') * 100))
    adv_great_pct = int(round(get_rd_great_rate(market, 'adv') * 100))

    gen_norm_pct = max(0, 100 - gen_fail_pct - gen_great_pct)
    mid_norm_pct = max(0, 100 - mid_fail_pct - mid_great_pct)
    adv_norm_pct = max(0, 100 - adv_fail_pct - adv_great_pct)

    gen_carry_pct = int(round(get_share_carryover_rate(market, 'gen') * 100))
    mid_carry_pct = int(round(get_share_carryover_rate(market, 'mid') * 100))
    adv_carry_pct = int(round(get_share_carryover_rate(market, 'adv') * 100))

    coe_pct = int(round(get_cost_of_equity(market) * 100))
    max_debt_limit = get_max_debt_limit(market)

    st.markdown("## 📖 公式ルールガイド")
    st.caption("※本シミュレーション内の金額はすべて **千円単位**（例：100,000 千円 ＝ 1億円）で表記・入力します。")

    st.markdown("### 1. ゲームの勝利条件（企業価値）")
    st.markdown(f"""
    最終順位は、最終ターン終了時の **企業価値（株主資本価値）** で決定されます。
    * **企業価値 ＝ 期末純資産簿価 ＋ 未認識の無形資産 ＋ のれん価値**（＝ 調整後純資産 ＋ のれん価値）
    * **のれん価値（二重計上を排除した算定）：**
      * 未認識の無形資産を純資産に加えた **調整後純資産**（純資産簿価 ＋ 未認識無形資産）と、R&D即時費用化を足し戻して陳腐化額を控除した **調整後利益**（当期純利益 ＋ 当期R&D費用 − 無形資産陳腐化額）から **調整後ROE** を算出します。
      * 調整後ROEと過年度からの成長トレンドをもとに3年後の調整後純資産を推計し、株主の期待収益率（資本コスト **{coe_pct}%**）を上回る（または下回る）超過成長分を現在価値へ割り引いてのれん価値を算出します。
    """)

    st.markdown("### 2. 初期状態（第1期開始時）")
    st.markdown("""
    * **現預金・資本金：** `100,000 千円`（1億円）
    * **借入金・設備・人員・在庫・無形資産：** すべてゼロ
    """)

    st.markdown("### 3. 3つの市場セグメントとシェアの決まり方")
    st.markdown("各チームは特性の異なる3つの半導体市場で戦います。")

    df_seg_rules = pd.DataFrame({
        "セグメント": ["📦 汎用品 (Generic)", "🚙 中間品 (Middle)", "🚀 先端品 (Advanced)"],
        "材料単価 (1個)": [
            f"{safe_int(m_param(market, 'gen_mat_price'))} 千円",
            f"{safe_int(m_param(market, 'mid_mat_price'))} 千円",
            f"{safe_int(m_param(market, 'adv_mat_price'))} 千円"
        ],
        "設定可能な販売単価": [
            f"{safe_int(m_param(market, 'gen_dumping_limit'))} 〜 {safe_int(m_param(market, 'gen_high_price_limit'))} 千円",
            f"{safe_int(m_param(market, 'mid_dumping_limit'))} 〜 {safe_int(m_param(market, 'mid_high_price_limit'))} 千円",
            f"{safe_int(m_param(market, 'adv_dumping_limit'))} 〜 {safe_int(m_param(market, 'adv_high_price_limit'))} 千円"
        ],
        "当期競争力バランス (価格 : 広告 : 技術力)": ["60% : 25% : 15%", "45% : 25% : 30%", "30% : 20% : 50%"],
        "前期シェア維持率 (ブランド効果)": [
            f"{gen_carry_pct}%（{100-gen_carry_pct}%が当期競争力）",
            f"{mid_carry_pct}%（{100-mid_carry_pct}%が当期競争力）",
            f"{adv_carry_pct}%（{100-adv_carry_pct}%が当期競争力）"
        ],
        "市場の特徴": [
            "価格競争型。顧客が乗り換えやすく、安く大量に売るほど有利",
            "バランス型。価格・広告・技術力に加え、一定の継続取引が効く",
            "技術・ブランド重視型。無形資産と前期シェアの維持力が最も強い"
        ]
    })
    st.dataframe(df_seg_rules, use_container_width=True, hide_index=True)

    st.markdown("""
    * **設定可能な販売単価（価格規制）：** 下限未満（ダンピング規制）または上限超（高値規制）の価格を設定した場合、**その市場では販売対象外となり、割当需要（売上）が 0個** になります。
    * **シェア（割当需要）の決まり方：**
      1. **当期競争力シェア：** 価格規制内の全チームの平均値を基準に、**価格の安さ**（市場平均価格 ÷ 自社価格）、**広告・営業費**（自社広告費 ÷ 市場平均広告費）、**技術力（無形資産）**（自社無形資産 ÷ 市場平均無形資産）の3要素を加重平均して算出します。
      2. **ブランド効果（前期シェアの引き継ぎ）：** 第2期以降は、**前期の実際の販売数量に基づく市場シェア**が一定の維持率（汎用・中間・先端で異なります）で翌期に引き継がれ、残りの枠を当期競争力シェアで奪い合います。在庫切れで販売数量を落とすと翌期に引き継ぐブランドシェアも低下します。
    * **実際の販売数量：** 配分された「割当需要」と「自社の製品在庫数」の**少ない方**が実際の販売数量になります（在庫不足の場合は機会損失が発生します）。
    """)

    st.markdown("### 4. 研究開発費 (R&D)・3段階判定・帳簿外無形資産")
    st.markdown(f"""
    * 研究開発費は当期の費用としてP/Lに全額計上され、B/Sには資産計上されません。
    * 開発の成否は毎期セグメントごとに判定され、成果は **帳簿外の無形資産**（毎期20%陳腐化）として蓄積されます。無形資産は市場競争力と企業価値の両方に直接プラスに働きます。
      * **📦 汎用品：** 失敗(0倍) **{gen_fail_pct}%** ／ 通常成功(1倍) **{gen_norm_pct}%** ／ 大成功(3倍) **{gen_great_pct}%**
      * **🚙 中間品：** 失敗(0倍) **{mid_fail_pct}%** ／ 通常成功(1倍) **{mid_norm_pct}%** ／ 大成功(3倍) **{mid_great_pct}%**
      * **🚀 先端品：** 失敗(0倍) **{adv_fail_pct}%** ／ 通常成功(1倍) **{adv_norm_pct}%** ／ 大成功(3倍) **{adv_great_pct}%**
    """)

    st.markdown("### 5. 生産・人件費・原価計算・在庫評価損")
    st.markdown("**技術者1人あたりの給料・採用費・解雇費（1期＝1年）**")

    hr_rows = []
    for seg, label in [('gen', '📦 汎用品 (Generic)'), ('mid', '🚙 中間品 (Middle)'), ('adv', '🚀 先端品 (Advanced)')]:
        sal = safe_int(m_param(market, f'{seg}_base_salary'))
        hire = safe_int(m_param(market, f'{seg}_hiring_cost'))
        fire = safe_int(m_param(market, f'{seg}_firing_cost'))
        monthly_man = (sal * 1000) / 12.0 / 10000.0
        monthly_k = sal / 12.0
        hr_rows.append({
            "セグメント": label,
            "給料（年額 / 1期）": f"{sal:,} 千円（{sal/10:.0f}万円）",
            "月額換算（÷12ヶ月）": f"約 {monthly_man:.1f}万円（約 {monthly_k:.0f}千円）",
            "採用費（1人）": f"{hire:,} 千円",
            "解雇費（1人）": f"{fire:,} 千円"
        })
    st.dataframe(pd.DataFrame(hr_rows), use_container_width=True, hide_index=True)

    st.markdown("""
    * **給料・労務費の発生ルール：** 新規採用した技術者には**採用した当期から**給料が発生します。解雇した技術者には当期から給料はかからず、解雇費のみ発生します。給料・採用費・解雇費はすべて「当期労務費」として製造原価報告書（C/R）に算入され、当期中に現金支出されます。
    * **材料の使用量：** **製品1個の生産につき、材料1個を使用します**（製品1個 ＝ 材料1個）。
    * **生産量の上限（ボトルネック）：** 実際の生産数量は「設備能力」「人員能力」「利用可能な材料在庫数」の**最も低い数値**に制限されます。
    * **減価償却費：** 設備は毎期、取得原価の20%ずつ定額償却されます。
    * **在庫評価損の処理：** **材料評価損**は製造原価報告書（C/R）を通じて当期製造原価に算入され、**製品評価損**は損益計算書（P/L）に表示されます。
    * **生産ゼロ時（遊休時）の処理：** 材料不足等で生産数量が0個となった期に発生した労務費・減価償却費・材料評価損は、製品在庫へ計上せず「遊休製造費用」として当期の売上原価へ直接計上します。
    """)

    st.markdown("### 6. 財務・借入上限・金利・ペナルティ")
    st.markdown(f"""
    * **借入金の上限（融資枠）：** 現在の借入上限は **{max_debt_limit:,} 千円（{max_debt_limit/100000:.1f}億円）** です（通常借入金と緊急借入金の合計残高が上限を超える新規借入はできません。返済はいつでも可能です。上限額は市場環境に応じて管理者が調整する場合があります）。
    * **適用金利の基準：** 各期の通常借入金に適用される金利は、**期首の貸借対照表（自己資本比率）** に基づいて決定されます。
    * **債務超過ペナルティ：** 期首純資産がマイナスの場合、適用金利が **20%** に跳ね上がります。
    * **緊急融資（自動発動）：** 期末に現預金がマイナスになった場合、不足分が年利 **20%** の「緊急借入金」として自動調達されます（次期以降、借入欄にマイナスを入力すると緊急借入金から優先返済されます）。
    """)

# =============================================================================
# ▼ トランザクション処理（排他制御・楽観的ロック・セッション照合）
# =============================================================================
@firestore.transactional
def tx_submit_decision(transaction, market_ref, team_ref, expected_session, expected_turn, expected_version, decision):
    m_snap = market_ref.get(transaction=transaction)
    t_snap = team_ref.get(transaction=transaction)

    if not m_snap.exists or not t_snap.exists:
        return False, "データが見つかりません。画面を再読込してください。"

    m_data = m_snap.to_dict()
    t_data = t_snap.to_dict()

    if safe_int(m_data.get('game_session_id', 1), 1) != expected_session:
        return False, "ゲームが初期化（リセット）されました。画面を再読込してください。"

    if safe_int(m_data.get('turn', 1), 1) != expected_turn:
        return False, f"すでに第 {m_data.get('turn')} 期へ移行しています。画面を再読込してください。"

    if m_data.get('submission_locked', False):
        return False, "現在、管理者により受付が締め切られています。提出・変更はできません。"

    current_version = safe_int(t_data.get('decision_version', 0), 0)
    if current_version != expected_version:
        return False, "他の端末またはタブで先に更新が行われました。画面を再読込して最新状態を確認してください。"

    # 借入返済上限・借入上限（融資枠）のチェック
    total_debt_now = safe_float(t_data.get('debt', 0)) + safe_float(t_data.get('emergency_debt', 0))
    max_repay = int(math.ceil(max(0.0, total_debt_now)))
    borrowing_val = safe_int(decision.get('borrowing', 0))
    if borrowing_val < -max_repay:
        return False, f"返済額が現在の借入残高合計（{max_repay:,.0f} 千円）を超えています。"

    max_debt_limit = get_max_debt_limit(m_data)
    if borrowing_val > 0 and (total_debt_now + borrowing_val) > max_debt_limit + 1e-6:
        avail_borrow = max(0, int(math.floor(max_debt_limit - total_debt_now)))
        return False, f"新規借入額が借入上限（{max_debt_limit:,.0f} 千円）を超えています（現在の新規借入可能枠：{avail_borrow:,.0f} 千円）。"

    for seg, label in [('gen', '汎用品'), ('mid', '中間品'), ('adv', '先端品')]:
        if safe_int(decision.get(f'{seg}_fire', 0)) > safe_int(t_data.get(f'{seg}_engineers', 0)):
            return False, f"{label}の解雇人数が現在の技術者数を超えています。"

    updated_at = now_jst_str()
    transaction.update(team_ref, {
        'current_decision': decision,
        'decision_submitted': True,
        'decision_turn': expected_turn,
        'decision_version': current_version + 1,
        'decision_updated_at': updated_at
    })
    return True, f"第 {expected_turn} 期の意思決定を受理しました（{updated_at}）。"

@firestore.transactional
def tx_cancel_decision(transaction, market_ref, team_ref, expected_session, expected_turn, expected_version):
    m_snap = market_ref.get(transaction=transaction)
    t_snap = team_ref.get(transaction=transaction)

    if not m_snap.exists or not t_snap.exists:
        return False, "データが見つかりません。画面を再読込してください。"

    m_data = m_snap.to_dict()
    t_data = t_snap.to_dict()

    if safe_int(m_data.get('game_session_id', 1), 1) != expected_session:
        return False, "ゲームが初期化（リセット）されました。画面を再読込してください。"

    if safe_int(m_data.get('turn', 1), 1) != expected_turn:
        return False, f"すでに第 {m_data.get('turn')} 期へ移行しているため、前期の提出は取り消せません。画面を再読込してください。"

    if m_data.get('submission_locked', False):
        return False, "現在、管理者により受付が締め切られています。取り消しはできません。"

    current_version = safe_int(t_data.get('decision_version', 0), 0)
    if current_version != expected_version:
        return False, "他の端末またはタブで状態が更新されています。画面を再読込してください。"

    if not is_submitted_for_turn(t_data, expected_turn):
        return False, "すでに未提出の状態です。画面を再読込してください。"

    updated_at = now_jst_str()
    transaction.update(team_ref, {
        'decision_submitted': False,
        'decision_turn': expected_turn,
        'decision_version': current_version + 1,
        'decision_updated_at': updated_at
    })
    return True, "提出を取り消しました。前回入力した内容から修正できます。"

@firestore.transactional
def tx_execute_settlement(transaction, market_ref, expected_session, expected_turn):
    """決算処理全体を1トランザクションで検証・計算・確定（Read before Write）"""
    m_snap = market_ref.get(transaction=transaction)
    if not m_snap.exists:
        return False, "市場データが見つかりません。"

    m_data = m_snap.to_dict()
    if safe_int(m_data.get('game_session_id', 1), 1) != expected_session:
        return False, "ゲームが初期化（リセット）されています。画面を再読込してください。"

    current_turn = safe_int(m_data.get('turn', 1), 1)
    if current_turn != expected_turn:
        return False, f"第 {expected_turn} 期の決算はすでに完了しています（現在：第 {current_turn} 期）。"

    if not m_data.get('submission_locked', False):
        return False, "決算を実行する前に、まず「受付を締め切る」ボタンを押してください。"

    for seg, label in [('gen', '汎用品'), ('mid', '中間品'), ('adv', '先端品')]:
        if safe_float(m_param(m_data, f'{seg}_total_demand')) < 0:
            return False, f"{label}の総需要がマイナスに設定されています。0以上に修正してください。"

    active_names = get_active_team_names(m_data)
    team_refs = {t_name: db.collection('teams').document(t_name) for t_name in active_names}

    all_teams_data = {}
    missing_teams = []
    unsubmitted_teams = []
    for t_name in active_names:
        snap = team_refs[t_name].get(transaction=transaction)
        if not snap.exists or snap.to_dict() is None:
            missing_teams.append(t_name)
        else:
            td = snap.to_dict()
            all_teams_data[t_name] = td
            if not is_submitted_for_turn(td, current_turn):
                unsubmitted_teams.append(t_name)

    if missing_teams:
        return False, f"参加名簿のチームデータが欠損しているため決算を停止しました: {', '.join(missing_teams)}"

    if unsubmitted_teams:
        return False, f"第 {current_turn} 期が未提出のチームがあります: {', '.join(unsubmitted_teams)}"

    cost_of_equity = get_cost_of_equity(m_data)
    base_ir = safe_float(m_param(m_data, 'base_interest_rate'), 0.05)
    tax_rate = safe_float(m_param(m_data, 'tax_rate'), 0.40)

    # =========================================================================
    # フェーズ1: 期首B/S比率（金利判定用）・生産・原価計算・R&D成否判定(3段階)
    # =========================================================================
    for t_name, t_data in all_teams_data.items():
        dec = t_data.get('current_decision') or {}

        beg_cash = safe_float(t_data.get('cash', 0))
        beg_mat_total = sum(safe_float(t_data.get(f'{s}_mat_inventory_value', 0)) for s in ['gen', 'mid', 'adv'])
        beg_prod_total = sum(safe_float(t_data.get(f'{s}_prod_inventory_value', 0)) for s in ['gen', 'mid', 'adv'])
        beg_equip_total = sum(
            safe_float(eq.get('book_value', 0))
            for s in ['gen', 'mid', 'adv']
            for eq in (t_data.get(f'{s}_equipment_list') or [])
        )
        beg_assets = beg_cash + beg_mat_total + beg_prod_total + beg_equip_total
        beg_net_assets = safe_float(t_data.get('capital', 0)) + safe_float(t_data.get('retained_earnings', 0))

        if beg_net_assets < 0:
            beg_eq_ratio = 0.0
            ir = base_ir + 0.15
        else:
            beg_eq_ratio = (beg_net_assets / beg_assets * 100.0) if beg_assets > 0 else 0.0
            if beg_eq_ratio < 10:
                ir = base_ir + 0.10
            elif beg_eq_ratio < 30:
                ir = base_ir + 0.05
            else:
                ir = base_ir

        borrowing_input = safe_float(dec.get('borrowing', 0))
        normal_debt = safe_float(t_data.get('debt', 0))
        em_debt = safe_float(t_data.get('emergency_debt', 0))

        if borrowing_input < 0:
            max_repay_exact = normal_debt + em_debt
            actual_repay = min(-borrowing_input, max_repay_exact)
            pay_em = min(actual_repay, em_debt)
            em_debt -= pay_em
            pay_normal = actual_repay - pay_em
            normal_debt -= pay_normal
            if abs(em_debt) < 1e-6:
                em_debt = 0.0
            if abs(normal_debt) < 1e-6:
                normal_debt = 0.0
            actual_borrowing = -actual_repay
        else:
            normal_debt += borrowing_input
            actual_borrowing = borrowing_input

        t_data['debt'] = normal_debt
        t_data['emergency_debt'] = em_debt
        t_data['cash'] = beg_cash + actual_borrowing

        tc = {
            'equip_val': 0.0, 'dep_exp': 0.0, 'labor_cost': 0.0,
            'mat_purchase': 0.0, 'rd_exp': 0.0,
            'beg_net_assets': beg_net_assets,
            'beg_equity_ratio': beg_eq_ratio, 'interest_rate': ir,
            'interest_exp': (normal_debt * ir) + (em_debt * 0.20)
        }

        for seg, cap_eq_multi, cap_hr_multi in [('gen', 2, 1000), ('mid', 1.5, 750), ('adv', 1, 500)]:
            beg_int = safe_float(t_data.get(f'{seg}_intangible', 0))
            rd_input = max(0.0, safe_float(dec.get(f'{seg}_rd', 0)))
            decay_int = beg_int * 0.20
            fail_rate = get_rd_fail_rate(m_data, seg)
            great_rate = get_rd_great_rate(m_data, seg)

            if rd_input > 0:
                roll = random.random()
                if roll < fail_rate:
                    rd_status = 'fail'
                    rd_effective = 0.0
                elif roll < min(1.0, fail_rate + great_rate):
                    rd_status = 'great_success'
                    rd_effective = rd_input * RD_GREAT_MULTIPLIER
                else:
                    rd_status = 'success'
                    rd_effective = float(rd_input)
            else:
                rd_status = 'none'
                rd_effective = 0.0

            end_int = (beg_int - decay_int) + rd_effective
            t_data[f'{seg}_intangible'] = end_int
            tc['rd_exp'] += rd_input
            tc[f'{seg}_intangible_beg'] = beg_int
            tc[f'{seg}_intangible_decay'] = decay_int
            tc[f'{seg}_intangible_end'] = end_int
            tc[f'{seg}_rd_exp'] = rd_input
            tc[f'{seg}_rd_status'] = rd_status
            tc[f'{seg}_rd_effective'] = rd_effective
            tc[f'{seg}_rd_fail_rate'] = fail_rate
            tc[f'{seg}_rd_great_rate'] = great_rate

            beg_mat_qty = safe_int(t_data.get(f'{seg}_mat_inventory_qty', 0))
            beg_mat_val = safe_float(t_data.get(f'{seg}_mat_inventory_value', 0))
            tc[f'{seg}_mat_beg_qty'] = beg_mat_qty
            tc[f'{seg}_mat_beg'] = beg_mat_val

            mat_order_qty = max(0, safe_int(dec.get(f'{seg}_mat', 0)))
            mat_cost = mat_order_qty * safe_float(m_param(m_data, f'{seg}_mat_price'))
            tc[f'{seg}_mat_purchase_qty'] = mat_order_qty
            tc[f'{seg}_mat_purchase'] = mat_cost

            t_data[f'{seg}_mat_inventory_qty'] = beg_mat_qty + mat_order_qty
            t_data[f'{seg}_mat_inventory_value'] = beg_mat_val + mat_cost
            tc['mat_purchase'] += mat_cost

            tc[f'{seg}_prod_beg_qty'] = safe_int(t_data.get(f'{seg}_prod_inventory_qty', 0))
            tc[f'{seg}_prod_beg_val'] = safe_float(t_data.get(f'{seg}_prod_inventory_value', 0))

            curr_eng = safe_int(t_data.get(f'{seg}_engineers', 0))
            hire_cnt = max(0, safe_int(dec.get(f'{seg}_hire', 0)))
            fire_cnt = min(max(0, safe_int(dec.get(f'{seg}_fire', 0))), curr_eng)
            t_data[f'{seg}_engineers'] = curr_eng + hire_cnt - fire_cnt

            invest_amt = max(0.0, safe_float(dec.get(f'{seg}_invest', 0)))
            eq_list = list(t_data.get(f'{seg}_equipment_list') or [])
            if invest_amt > 0:
                eq_list.append({'initial_cost': invest_amt, 'book_value': invest_amt})
            t_data[f'{seg}_equipment_list'] = eq_list

            seg_dep = 0.0
            seg_eq_val = 0.0
            for eq in eq_list:
                bv = safe_float(eq.get('book_value', 0))
                ic = safe_float(eq.get('initial_cost', 0))
                if bv > 0:
                    dep = min(ic * 0.2, bv)
                    bv -= dep
                    if abs(bv) < 1e-6:
                        bv = 0.0
                    eq['book_value'] = bv
                    seg_dep += dep
                seg_eq_val += bv
            tc['equip_val'] += seg_eq_val
            tc['dep_exp'] += seg_dep
            tc[f'{seg}_end_equip_val'] = seg_eq_val
            tc[f'{seg}_end_engineers'] = t_data[f'{seg}_engineers']

            labor = (
                (t_data[f'{seg}_engineers'] * safe_float(m_param(m_data, f'{seg}_base_salary')))
                + (hire_cnt * safe_float(m_param(m_data, f'{seg}_hiring_cost')))
                + (fire_cnt * safe_float(m_param(m_data, f'{seg}_firing_cost')))
            )
            tc['labor_cost'] += labor
            tc[f'{seg}_labor'] = labor
            tc[f'{seg}_dep'] = seg_dep

            # 製品1個につき材料1個を消費
            b_factor = max(0.0, safe_float(m_param(m_data, f'{seg}_bottleneck_factor'), 1.0))
            actual_prod = int(max(0, min(
                seg_eq_val * cap_eq_multi * b_factor,
                t_data[f'{seg}_engineers'] * cap_hr_multi * b_factor,
                t_data[f'{seg}_mat_inventory_qty']
            )))

            if t_data[f'{seg}_mat_inventory_qty'] > 0 and actual_prod > 0:
                used_mat_val = t_data[f'{seg}_mat_inventory_value'] * (actual_prod / t_data[f'{seg}_mat_inventory_qty'])
            else:
                used_mat_val = 0.0

            t_data[f'{seg}_mat_inventory_qty'] -= actual_prod
            t_data[f'{seg}_mat_inventory_value'] -= used_mat_val
            if t_data[f'{seg}_mat_inventory_qty'] <= 0:
                rem_mat_val = t_data[f'{seg}_mat_inventory_value']
                if rem_mat_val > 0:
                    used_mat_val += rem_mat_val
                t_data[f'{seg}_mat_inventory_qty'] = 0
                t_data[f'{seg}_mat_inventory_value'] = 0.0

            tc[f'{seg}_mat_used_qty'] = actual_prod
            tc[f'{seg}_mat_used'] = used_mat_val
            tc[f'{seg}_mat_end_qty'] = t_data[f'{seg}_mat_inventory_qty']
            tc[f'{seg}_mat_end'] = t_data[f'{seg}_mat_inventory_value']

            inv_cost_rate = safe_float(m_param(m_data, f'{seg}_inventory_cost_rate'))
            mat_loss = t_data[f'{seg}_mat_inventory_value'] * inv_cost_rate
            t_data[f'{seg}_mat_inventory_value'] -= mat_loss
            tc[f'{seg}_mat_val_loss'] = mat_loss
            tc[f'{seg}_mat_end_after_loss'] = t_data[f'{seg}_mat_inventory_value']

            mfg_cost = used_mat_val + labor + seg_dep + mat_loss
            tc[f'{seg}_prod_mfg_qty'] = actual_prod
            tc[f'{seg}_mfg_cost'] = mfg_cost

            if actual_prod > 0:
                tc[f'{seg}_idle_mfg_cost'] = 0.0
                t_data[f'{seg}_prod_inventory_qty'] = safe_int(t_data.get(f'{seg}_prod_inventory_qty', 0)) + actual_prod
                t_data[f'{seg}_prod_inventory_value'] = safe_float(t_data.get(f'{seg}_prod_inventory_value', 0)) + mfg_cost
            else:
                tc[f'{seg}_idle_mfg_cost'] = mfg_cost

        t_data['temp_calc'] = tc

    # =========================================================================
    # フェーズ2: 市場シェア・配分（前期シェア引き継ぎ＋当期競争力）
    # =========================================================================
    seg_weights = {
        'gen': (0.60, 0.25, 0.15),  # 価格, 広告費, 無形資産
        'mid': (0.45, 0.25, 0.30),
        'adv': (0.30, 0.20, 0.50)
    }

    def get_final_shares(seg, limit_low, limit_high):
        eligible = [
            t for t, d in all_teams_data.items()
            if limit_low <= safe_float((d.get('current_decision') or {}).get(f'{seg}_price', 0)) <= limit_high
        ]
        if not eligible:
            return {t: 0.0 for t in all_teams_data.keys()}, {t: 0.0 for t in all_teams_data.keys()}

        w_p, w_s, w_i = seg_weights[seg]
        avg_p = sum(safe_float((all_teams_data[t].get('current_decision') or {}).get(f'{seg}_price', 0)) for t in eligible) / len(eligible)
        avg_s = sum(safe_float((all_teams_data[t].get('current_decision') or {}).get(f'{seg}_sga', 0)) for t in eligible) / len(eligible)
        avg_i = sum(safe_float(all_teams_data[t].get(f'{seg}_intangible', 0)) for t in eligible) / len(eligible)

        raw_scores = {}
        for t in all_teams_data.keys():
            if t in eligible:
                dec_t = all_teams_data[t].get('current_decision') or {}
                p_val = safe_float(dec_t.get(f'{seg}_price', 1))
                s_val = safe_float(dec_t.get(f'{seg}_sga', 0))
                i_val = safe_float(all_teams_data[t].get(f'{seg}_intangible', 0))

                p_score = avg_p / p_val if p_val > 0 else 0.0
                s_score = (s_val / avg_s) if avg_s > 0 else 1.0
                i_score = (i_val / avg_i) if avg_i > 0 else 1.0
                raw_scores[t] = (p_score * w_p) + (s_score * w_s) + (i_score * w_i)
            else:
                raw_scores[t] = 0.0

        total_raw = sum(raw_scores.values()) or 1.0
        comp_shares = {t: raw_scores[t] / total_raw for t in all_teams_data.keys()}

        prev_shares = {t: max(0.0, safe_float(all_teams_data[t].get(f'{seg}_prev_share', 0.0))) for t in all_teams_data.keys()}
        carry_rate = get_share_carryover_rate(m_data, seg)

        carried_map = {t: (carry_rate * prev_shares[t] if t in eligible else 0.0) for t in all_teams_data.keys()}
        total_carried = min(1.0, sum(carried_map.values()))
        remaining_pool = max(0.0, 1.0 - total_carried)

        final_shares = {
            t: (carried_map[t] + remaining_pool * comp_shares[t]) if t in eligible else 0.0
            for t in all_teams_data.keys()
        }
        return final_shares, prev_shares

    final_shares = {}
    prev_shares_used = {}
    for seg in ['gen', 'mid', 'adv']:
        f_sh, p_sh = get_final_shares(
            seg,
            safe_float(m_param(m_data, f'{seg}_dumping_limit')),
            safe_float(m_param(m_data, f'{seg}_high_price_limit'))
        )
        final_shares[seg] = f_sh
        prev_shares_used[seg] = p_sh

    # =========================================================================
    # フェーズ3: 売上・利益確定・実績市場シェア更新・貸借一致検証・企業価値算定
    # =========================================================================
    seg_total_sales_qty = {'gen': 0, 'mid': 0, 'adv': 0}

    for t_name, t_data in all_teams_data.items():
        dec = t_data.get('current_decision') or {}
        tc = t_data['temp_calc']
        t_res = {
            'revenue': 0.0, 'cogs': 0.0, 'sga': 0.0,
            'rd_exp': tc['rd_exp'], 'prod_valuation_loss': 0.0, 'valuation_loss': 0.0
        }

        for seg in ['gen', 'mid', 'adv']:
            total_demand = max(0.0, safe_float(m_param(m_data, f'{seg}_total_demand')))
            alloc = int(total_demand * final_shares[seg][t_name])
            avail_prod_qty = safe_int(t_data.get(f'{seg}_prod_inventory_qty', 0))
            sales_qty = min(alloc, avail_prod_qty)
            seg_total_sales_qty[seg] += sales_qty
            unit_cost = (safe_float(t_data.get(f'{seg}_prod_inventory_value', 0)) / avail_prod_qty) if avail_prod_qty > 0 else 0.0

            seg_price = safe_float(dec.get(f'{seg}_price', 0))
            seg_rev = sales_qty * seg_price
            seg_sales_cogs = sales_qty * unit_cost
            t_data[f'{seg}_prod_inventory_qty'] = avail_prod_qty - sales_qty
            t_data[f'{seg}_prod_inventory_value'] = safe_float(t_data.get(f'{seg}_prod_inventory_value', 0)) - seg_sales_cogs

            seg_idle_cost = tc[f'{seg}_idle_mfg_cost']
            if t_data[f'{seg}_prod_inventory_qty'] <= 0:
                rem_prod_val = t_data[f'{seg}_prod_inventory_value']
                if rem_prod_val > 0:
                    seg_idle_cost += rem_prod_val
                t_data[f'{seg}_prod_inventory_qty'] = 0
                t_data[f'{seg}_prod_inventory_value'] = 0.0

            seg_cogs = seg_sales_cogs + seg_idle_cost

            inv_cost_rate = safe_float(m_param(m_data, f'{seg}_inventory_cost_rate'))
            prod_loss = t_data[f'{seg}_prod_inventory_value'] * inv_cost_rate
            t_data[f'{seg}_prod_inventory_value'] -= prod_loss

            seg_sga = max(0.0, safe_float(dec.get(f'{seg}_sga', 0)))
            t_res['revenue'] += seg_rev
            t_res['cogs'] += seg_cogs
            t_res['sga'] += seg_sga
            t_res['prod_valuation_loss'] += prod_loss
            t_res['valuation_loss'] += prod_loss

            t_res[f'{seg}_price'] = seg_price
            t_res[f'{seg}_alloc_demand'] = alloc
            t_res[f'{seg}_sales_qty'] = sales_qty
            t_res[f'{seg}_prev_share_used'] = prev_shares_used[seg][t_name]
            t_res[f'{seg}_alloc_share'] = final_shares[seg][t_name]
            t_res[f'{seg}_share_carryover_rate'] = get_share_carryover_rate(m_data, seg)
            t_res[f'{seg}_revenue'] = seg_rev
            t_res[f'{seg}_cogs'] = seg_cogs
            t_res[f'{seg}_idle_mfg_cost'] = seg_idle_cost
            t_res[f'{seg}_sga_exp'] = seg_sga
            t_res[f'{seg}_rd_exp'] = tc[f'{seg}_rd_exp']
            t_res[f'{seg}_rd_status'] = tc[f'{seg}_rd_status']
            t_res[f'{seg}_rd_effective'] = tc[f'{seg}_rd_effective']
            t_res[f'{seg}_rd_fail_rate'] = tc[f'{seg}_rd_fail_rate']
            t_res[f'{seg}_rd_great_rate'] = tc[f'{seg}_rd_great_rate']

            t_res[f'{seg}_mat_beg_qty'] = tc[f'{seg}_mat_beg_qty']
            t_res[f'{seg}_mat_purchase_qty'] = tc[f'{seg}_mat_purchase_qty']
            t_res[f'{seg}_mat_used_qty'] = tc[f'{seg}_mat_used_qty']
            t_res[f'{seg}_mat_end_qty'] = tc[f'{seg}_mat_end_qty']
            t_res[f'{seg}_mat_val_loss'] = tc[f'{seg}_mat_val_loss']
            t_res[f'{seg}_mat_end_after_loss'] = tc[f'{seg}_mat_end_after_loss']

            t_res[f'{seg}_prod_beg_qty'] = tc[f'{seg}_prod_beg_qty']
            t_res[f'{seg}_prod_beg_val'] = tc[f'{seg}_prod_beg_val']
            t_res[f'{seg}_prod_mfg_qty'] = tc[f'{seg}_prod_mfg_qty']
            t_res[f'{seg}_prod_end_qty'] = t_data[f'{seg}_prod_inventory_qty']
            t_res[f'{seg}_prod_val_loss'] = prod_loss
            t_res[f'{seg}_prod_end_val'] = t_data[f'{seg}_prod_inventory_value']
            t_res[f'{seg}_end_engineers'] = tc[f'{seg}_end_engineers']
            t_res[f'{seg}_end_equip_val'] = tc[f'{seg}_end_equip_val']

            t_res[f'{seg}_mat_beg'] = tc[f'{seg}_mat_beg']
            t_res[f'{seg}_mat_purchase'] = tc[f'{seg}_mat_purchase']
            t_res[f'{seg}_mat_end'] = tc[f'{seg}_mat_end']
            t_res[f'{seg}_mat_used'] = tc[f'{seg}_mat_used']
            t_res[f'{seg}_labor'] = tc[f'{seg}_labor']
            t_res[f'{seg}_dep'] = tc[f'{seg}_dep']
            t_res[f'{seg}_mfg_cost'] = tc[f'{seg}_mfg_cost']

            t_res[f'{seg}_intangible_beg'] = tc[f'{seg}_intangible_beg']
            t_res[f'{seg}_intangible_decay'] = tc[f'{seg}_intangible_decay']
            t_res[f'{seg}_intangible_end'] = tc[f'{seg}_intangible_end']

        t_res['gross_profit'] = t_res['revenue'] - t_res['cogs']
        t_res['op_profit'] = t_res['gross_profit'] - t_res['sga'] - t_res['rd_exp']
        pre_tax = t_res['op_profit'] - tc['interest_exp'] - t_res['prod_valuation_loss']
        t_res['pre_tax_income'] = pre_tax
        t_res['tax'] = pre_tax * tax_rate if pre_tax > 0 else 0.0
        t_res['net_income'] = pre_tax - t_res['tax']
        t_res['interest_exp'] = tc['interest_exp']

        cash_out = (
            sum(max(0.0, safe_float(dec.get(f'{s}_invest', 0))) for s in ['gen', 'mid', 'adv'])
            + tc['mat_purchase'] + tc['labor_cost'] + t_res['sga'] + t_res['rd_exp']
            + tc['interest_exp'] + t_res['tax']
        )
        t_data['cash'] += (t_res['revenue'] - cash_out)

        if t_data['cash'] < 0:
            t_data['emergency_debt'] = safe_float(t_data.get('emergency_debt', 0)) - t_data['cash']
            t_data['cash'] = 0.0

        t_data['retained_earnings'] = safe_float(t_data.get('retained_earnings', 0)) + t_res['net_income']

        end_mat_inv = sum(safe_float(t_data[f'{s}_mat_inventory_value']) for s in ['gen', 'mid', 'adv'])
        end_prod_inv = sum(safe_float(t_data[f'{s}_prod_inventory_value']) for s in ['gen', 'mid', 'adv'])
        total_assets = t_data['cash'] + end_mat_inv + end_prod_inv + tc['equip_val']
        total_liab = safe_float(t_data.get('debt', 0)) + safe_float(t_data.get('emergency_debt', 0))
        end_net_assets = safe_float(t_data.get('capital', 0)) + t_data['retained_earnings']

        if abs(total_assets - (total_liab + end_net_assets)) > 1e-3:
            return False, (
                f"会計上の貸借不一致を検知したため決算を中断しました（{t_name}: "
                f"資産合計={total_assets:,.2f} 千円, 負債純資産合計={total_liab + end_net_assets:,.2f} 千円）。"
            )

        end_eq_ratio = 0.0 if end_net_assets < 0 else ((end_net_assets / total_assets * 100.0) if total_assets > 0 else 0.0)

        # ---------------------------------------------------------------------
        # 企業価値（株主資本価値）とのれん算定（無形資産込み調整後ベース・税効果なし）
        # ---------------------------------------------------------------------
        beg_intangible_total = sum(tc[f'{s}_intangible_beg'] for s in ['gen', 'mid', 'adv'])
        total_intangible_decay = sum(tc[f'{s}_intangible_decay'] for s in ['gen', 'mid', 'adv'])
        total_intangible_end = sum(tc[f'{s}_intangible_end'] for s in ['gen', 'mid', 'adv'])

        beg_adj_net_assets = tc['beg_net_assets'] + beg_intangible_total
        end_adj_net_assets = end_net_assets + total_intangible_end
        adj_net_income = t_res['net_income'] + tc['rd_exp'] - total_intangible_decay

        roe_denom = max(beg_adj_net_assets, 100000.0)
        adj_roe_curr = adj_net_income / roe_denom

        hist_existing = t_data.get('history') or {}
        prev_key = str(current_turn - 1)
        if current_turn > 1 and prev_key in hist_existing:
            prev_h = hist_existing[prev_key]
            if 'adj_roe' in prev_h:
                prev_roe = safe_float(prev_h['adj_roe'])
                delta_roe = adj_roe_curr - prev_roe
            elif 'roe' in prev_h:
                prev_roe = safe_float(prev_h['roe'])
                delta_roe = adj_roe_curr - prev_roe
            else:
                delta_roe = 0.0
        else:
            delta_roe = 0.0

        proj_roe_1 = clamp(adj_roe_curr + 0.50 * delta_roe, -0.50, 1.00)
        proj_roe_2 = clamp(proj_roe_1 + 0.25 * delta_roe, -0.50, 1.00)
        proj_roe_3 = clamp(proj_roe_2 + 0.125 * delta_roe, -0.50, 1.00)

        if end_adj_net_assets > 0:
            proj_adj_net_assets_3y = end_adj_net_assets * (1.0 + proj_roe_1) * (1.0 + proj_roe_2) * (1.0 + proj_roe_3)
            goodwill_value = (proj_adj_net_assets_3y / ((1.0 + cost_of_equity) ** 3)) - end_adj_net_assets
        else:
            proj_adj_net_assets_3y = end_adj_net_assets
            goodwill_value = 0.0

        corporate_value = end_adj_net_assets + goodwill_value

        t_res['end_cash'] = t_data['cash']
        t_res['end_mat_inv'] = end_mat_inv
        t_res['end_prod_inv'] = end_prod_inv
        t_res['end_debt'] = safe_float(t_data.get('debt', 0))
        t_res['end_emergency_debt'] = safe_float(t_data.get('emergency_debt', 0))
        t_res['end_capital'] = safe_float(t_data.get('capital', 0))
        t_res['end_retained_earnings'] = t_data['retained_earnings']
        t_res['beg_equity_ratio'] = tc['beg_equity_ratio']
        t_res['end_equity_ratio'] = end_eq_ratio
        t_res['equity_ratio'] = end_eq_ratio
        t_res['interest_rate'] = tc['interest_rate']
        t_res['total_equip_value'] = tc['equip_val']
        t_res['total_assets'] = total_assets

        t_res['adj_net_income'] = adj_net_income
        t_res['end_adj_net_assets'] = end_adj_net_assets
        t_res['adj_roe'] = adj_roe_curr
        t_res['roe'] = adj_roe_curr
        t_res['delta_roe'] = delta_roe
        t_res['proj_net_assets_3y'] = proj_adj_net_assets_3y
        t_res['cost_of_equity'] = cost_of_equity
        t_res['total_intangible_end'] = total_intangible_end
        t_res['goodwill_value'] = goodwill_value
        t_res['corporate_value'] = corporate_value

        t_data['corporate_value'] = corporate_value
        t_data.setdefault('history', {})[str(current_turn)] = t_res
        del t_data['temp_calc']
        t_data['decision_submitted'] = False
        t_data['decision_turn'] = current_turn + 1
        t_data['decision_version'] = safe_int(t_data.get('decision_version', 0)) + 1
        t_data['decision_updated_at'] = now_jst_str()

    # 当期の実績市場シェア（販売数量ベース）を確定し、次期のブランド引き継ぎ用に保存
    for t_name, t_data in all_teams_data.items():
        t_res = t_data['history'][str(current_turn)]
        for seg in ['gen', 'mid', 'adv']:
            tot_q = seg_total_sales_qty[seg]
            actual_share = (t_res[f'{seg}_sales_qty'] / tot_q) if tot_q > 0 else 0.0
            t_res[f'{seg}_market_share'] = actual_share
            t_data[f'{seg}_prev_share'] = actual_share

    for t_name, t_data in all_teams_data.items():
        transaction.set(team_refs[t_name], t_data)

    transaction.update(market_ref, {
        'turn': current_turn + 1,
        'submission_locked': False
    })
    return True, f"第 {current_turn} 期の決算処理が完了しました（第 {current_turn + 1} 期へ移行）。"

# =============================================================================
# ▼ 共通UIコンポーネント：全チーム業績一覧 & 個別財務諸表
# =============================================================================
def render_single_team_fs(target_team, target_data, selected_turn, is_latest_turn):
    """指定チームの個別財務諸表（P/L・B/S）を赤字ハイライト付きで表示"""
    if selected_turn not in (target_data or {}).get('history', {}):
        st.info(f"第 {selected_turn} 期のデータがありません。")
        return

    t_res = target_data['history'][selected_turn]
    t_bs = get_bs_snapshot(target_data, t_res, is_latest_turn)
    t_val = get_valuation_metrics(target_data, t_res, is_latest_turn)
    st.markdown(f"### {target_team} の第 {selected_turn} 期 実績（企業価値: {fmt_int_clean(t_val['corporate_value'])} 千円）")
    ot1, ot2 = st.columns(2)
    with ot1:
        st.markdown("**損益計算書 (P/L)（単位：千円）**")
        t_prod_val_loss_pl = safe_float(t_res.get('prod_valuation_loss', t_res.get('valuation_loss', 0)))
        df_t_pl = pd.DataFrame({
            "科目": ["売上高", "売上原価", "売上総利益", "広告・営業費 (SGA)", "研究開発費 (R&D)", "営業利益", "支払利息", "製品評価損", "税引前当期純利益", "法人税等 (40%)", "当期純利益"],
            "金額 (千円)": [
                safe_float(t_res.get('revenue', 0)), safe_float(t_res.get('cogs', 0)),
                safe_float(t_res.get('gross_profit', 0)), safe_float(t_res.get('sga', 0)),
                safe_float(t_res.get('rd_exp', 0)), safe_float(t_res.get('op_profit', 0)),
                safe_float(t_res.get('interest_exp', 0)), t_prod_val_loss_pl,
                safe_float(t_res.get('pre_tax_income', 0)), safe_float(t_res.get('tax', 0)),
                safe_float(t_res.get('net_income', 0))
            ]
        })
        st.dataframe(style_single_pl(df_t_pl), use_container_width=True, hide_index=True)

    with ot2:
        st.markdown("**貸借対照表 (B/S)（単位：千円）**")
        df_t_bs = pd.DataFrame({
            "科目": ["現預金", "材料在庫", "製品在庫", "設備(簿価)", "【資産合計】", "通常借入金", "緊急借入金 (20%)", "【負債合計】", "資本金", "利益剰余金", "【純資産合計】"],
            "金額 (千円)": [
                t_bs['cash'], t_bs['mat_inv'], t_bs['prod_inv'], t_bs['equip_val'], t_bs['total_assets'],
                t_bs['debt'], t_bs['em_debt'], t_bs['total_liab'], t_bs['capital'], t_bs['re'], t_bs['net_assets']
            ]
        })
        st.dataframe(style_single_bs(df_t_bs), use_container_width=True, hide_index=True)
        st.caption(
            f"※【参考・帳簿外】未認識無形資産: {fmt_int_clean(t_val['total_intangible'])} 千円 ／ "
            f"のれん価値: {fmt_int_clean(t_val['goodwill'])} 千円 ／ 企業価値: {fmt_int_clean(t_val['corporate_value'])} 千円"
        )

def render_all_teams_intelligence(all_teams_data, current_turn, view_t, is_latest, key_prefix):
    """全チーム業績一覧（インテリジェンス情報）の共通表示コンポーネント（単位：千円）"""
    t_rank, t_pl, t_bs, t_seg = st.tabs([
        f"🏆 企業価値・利益剰余金 ランキング & 推移 (第{view_t}期)",
        f"📑 損益計算書 一覧 (第{view_t}期)",
        f"💰 貸借対照表 一覧 (第{view_t}期末)",
        f"🔍 セグメント別 詳細一覧 (第{view_t}期)"
    ])

    ranking_rows = []
    pl_data_list = []
    bs_data_list = []
    seg_data_list = []

    for t_name, t_data in sorted(all_teams_data.items()):
        hist = t_data.get('history') or {}
        if view_t in hist:
            h = hist[view_t]
            bs = get_bs_snapshot(t_data, h, is_latest)
            val = get_valuation_metrics(t_data, h, is_latest)
            comp_name = str(t_data.get('company_name', '')).strip() or "—"

            # ランキング表のみ会社名を含める
            ranking_rows.append({
                "チーム": t_name,
                "会社名": comp_name,
                "【企業価値】": val['corporate_value'],
                "利益剰余金": bs['re'],
                "期末純資産簿価": val['net_assets'],
                "未認識無形資産": val['total_intangible'],
                "のれん価値": val['goodwill'],
                "調整後ROE": val['adj_roe'] * 100.0,
                "調整後ROE前期比": val['delta_roe'] * 100.0,
                "3年後予想純資産(調整後)": val['proj_net_assets_3y']
            })

            # P/L・B/S・セグメント一覧はシンプルなチーム名のみ
            prod_val_loss_pl = safe_float(h.get('prod_valuation_loss', h.get('valuation_loss', 0)))
            pl_data_list.append({
                "チーム": t_name,
                "売上高": safe_float(h.get('revenue', 0)), "売上原価": safe_float(h.get('cogs', 0)),
                "売上総利益": safe_float(h.get('gross_profit', 0)), "広告・営業費": safe_float(h.get('sga', 0)),
                "研究開発費": safe_float(h.get('rd_exp', 0)), "営業利益": safe_float(h.get('op_profit', 0)),
                "支払利息": safe_float(h.get('interest_exp', 0)), "製品評価損": prod_val_loss_pl,
                "法人税等": safe_float(h.get('tax', 0)), "当期純利益": safe_float(h.get('net_income', 0))
            })

            bs_data_list.append({
                "チーム": t_name, "現預金": bs['cash'], "在庫合計": bs['mat_inv'] + bs['prod_inv'],
                "設備(簿価)": bs['equip_val'], "【総資産】": bs['total_assets'],
                "通常借入金": bs['debt'], "緊急借入金": bs['em_debt'],
                "資本金": bs['capital'], "利益剰余金": bs['re'],
                "【純資産】": bs['net_assets'],
                "未認識無形資産": val['total_intangible'],
                "のれん価値": val['goodwill'],
                "【企業価値】": val['corporate_value']
            })

            for seg, label in [('gen', '汎用品'), ('mid', '中間品'), ('adv', '先端品')]:
                rev = safe_float(h.get(f'{seg}_revenue', 0))
                cogs = safe_float(h.get(f'{seg}_cogs', 0))
                sga = safe_float(h.get(f'{seg}_sga_exp', 0))
                rd = safe_float(h.get(f'{seg}_rd_exp', 0))
                rd_label, rd_eff = format_rd_status(h, seg)
                prod_mfg_qty = safe_int(h.get(f'{seg}_prod_mfg_qty', 0))
                mfg_cost = safe_float(h.get(f'{seg}_mfg_cost', 0))
                unit_mfg = (mfg_cost / prod_mfg_qty) if prod_mfg_qty > 0 else 0.0

                seg_data_list.append({
                    "チーム": t_name,
                    "セグメント": label,
                    "販売単価": safe_float(h.get(f'{seg}_price', 0)),
                    "販売数量": safe_int(h.get(f'{seg}_sales_qty', 0)),
                    "市場シェア": safe_float(h.get(f'{seg}_market_share', 0.0)) * 100.0,
                    "売上高": rev,
                    "売上原価": cogs,
                    "広告費": sga,
                    "研究開発費": rd,
                    "R&D結果": rd_label,
                    "無形資産加算額": rd_eff,
                    "セグメント利益": (rev - cogs) - sga - rd,
                    "期首材料棚卸高": safe_float(h.get(f'{seg}_mat_beg', 0)),
                    "当期材料仕入高": safe_float(h.get(f'{seg}_mat_purchase', 0)),
                    "期末材料棚卸高(評価損前)": safe_float(h.get(f'{seg}_mat_end', 0)),
                    "当期材料費": safe_float(h.get(f'{seg}_mat_used', 0)),
                    "当期労務費": safe_float(h.get(f'{seg}_labor', 0)),
                    "減価償却費": safe_float(h.get(f'{seg}_dep', 0)),
                    "材料評価損(原価算入)": safe_float(h.get(f'{seg}_mat_val_loss', 0)),
                    "当期製品製造原価": mfg_cost,
                    "遊休製造費用(原価直課)": safe_float(h.get(f'{seg}_idle_mfg_cost', 0)),
                    "期首材料在庫数量": safe_int(h.get(f'{seg}_mat_beg_qty', 0)),
                    "当期材料仕入数量": safe_int(h.get(f'{seg}_mat_purchase_qty', 0)),
                    "期末材料在庫数量": safe_int(h.get(f'{seg}_mat_end_qty', 0)),
                    "期末材料在庫金額": safe_float(h.get(f'{seg}_mat_end_after_loss', h.get(f'{seg}_mat_end', 0))),
                    "期首製品在庫数量": safe_int(h.get(f'{seg}_prod_beg_qty', 0)),
                    "当期製品完成数量": prod_mfg_qty,
                    "期末製品在庫数量": safe_int(h.get(f'{seg}_prod_end_qty', 0)),
                    "期末製品在庫金額": safe_float(h.get(f'{seg}_prod_end_val', 0)),
                    "製品評価損(P/L計上)": safe_float(h.get(f'{seg}_prod_val_loss', 0)),
                    "当期完成品製造単価": unit_mfg,
                    "期末無形資産": safe_float(h.get(f'{seg}_intangible_end', 0))
                })

    with t_rank:
        if ranking_rows:
            rank_sort_mode = st.radio(
                "順位の並び替え基準",
                ["企業価値 順（最終順位）", "利益剰余金 順（簿価ベース）"],
                horizontal=True,
                key=f"{key_prefix}_rank_sort"
            )
            sort_col = "【企業価値】" if rank_sort_mode == "企業価値 順（最終順位）" else "利益剰余金"
            df_rank = pd.DataFrame(ranking_rows).sort_values(sort_col, ascending=False).reset_index(drop=True)
            df_rank.insert(0, "順位", [f"{i+1}位" for i in range(len(df_rank))])

            st.markdown(f"**第 {view_t} 期 {rank_sort_mode} ランキング（金額単位：千円）**")
            st.caption("企業価値 ＝ 期末純資産簿価 ＋ 未認識無形資産 ＋ のれん価値（無形資産込み調整後ROEの成長トレンドに基づく3年後予想純資産の超過成長分の現在価値）")
            st.dataframe(
                df_rank.style.format({
                    "【企業価値】": fmt_int_clean,
                    "利益剰余金": fmt_int_clean,
                    "期末純資産簿価": fmt_int_clean,
                    "未認識無形資産": fmt_int_clean,
                    "のれん価値": fmt_int_clean,
                    "調整後ROE": "{:.1f}%",
                    "調整後ROE前期比": "{:+.1f}%pt",
                    "3年後予想純資産(調整後)": fmt_int_clean
                }),
                use_container_width=True,
                hide_index=True
            )
        else:
            st.info(f"第 {view_t} 期のデータがありません。")

        st.markdown("---")
        chart_metric = st.radio(
            "推移グラフの表示指標",
            ["企業価値（最終スコア）", "利益剰余金（簿価ベース）"],
            horizontal=True,
            key=f"{key_prefix}_chart_metric"
        )
        history_rows = []
        for t_num in range(1, current_turn):
            for t_name, t_data in sorted(all_teams_data.items()):
                hist = t_data.get('history') or {}
                if str(t_num) in hist:
                    h_item = hist[str(t_num)]
                    val_item = get_valuation_metrics(t_data, h_item, t_num == current_turn - 1)
                    y_val = val_item['corporate_value'] if chart_metric == "企業価値（最終スコア）" else safe_float(h_item.get('end_retained_earnings', 0))
                    history_rows.append({'Turn': t_num, 'Team': format_team_label(t_name, t_data), 'Value': y_val})
        if history_rows:
            fig = px.line(pd.DataFrame(history_rows), x='Turn', y='Value', color='Team', markers=True)
            fig.update_layout(yaxis_title=f"{chart_metric} (千円)", xaxis_title="期 (Turn)")
            fig.update_xaxes(dtick=1)
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("推移データがありません。")

    with t_pl:
        if pl_data_list:
            st.caption("単位：千円（当期純損失は赤字表示）")
            df_pl = pd.DataFrame(pl_data_list)
            st.dataframe(style_all_pl(df_pl), use_container_width=True, hide_index=True)
        else:
            st.info(f"第 {view_t} 期のデータがありません。")

    with t_bs:
        if bs_data_list:
            st.caption("単位：千円（現預金マイナス・緊急借入発生時は赤字表示）")
            df_bs = pd.DataFrame(bs_data_list)
            st.dataframe(style_all_bs(df_bs), use_container_width=True, hide_index=True)
        else:
            st.info(f"第 {view_t} 期のデータがありません。")

    with t_seg:
        if seg_data_list:
            st.caption("金額単位：千円 ／ 数量単位：個 ／ 市場シェア：販売数量ベース (%) ※ヘッダ行と左端2列（チーム・セグメント）はスクロール時に固定されます")
            seg_filter = st.radio(
                "表示するセグメント",
                ["すべて", "汎用品", "中間品", "先端品"],
                horizontal=True,
                key=f"{key_prefix}_seg_filter"
            )
            df_seg = pd.DataFrame(seg_data_list)
            if seg_filter != "すべて":
                df_seg = df_seg[df_seg["セグメント"] == seg_filter]

            render_segment_sticky_table(df_seg)
        else:
            st.info(f"第 {view_t} 期のデータがありません。")

# =============================================================================
# ▼ メイン画面の読み込み
# =============================================================================
market = get_market_state()
if not market:
    st.error("データベースが初期化されていません。init_v3.py を実行してください。")
    st.stop()

active_teams_list = get_active_team_names(market)
current_session_id = safe_int(market.get('game_session_id', 1), 1)
current_turn = safe_int(market.get('turn', 1), 1)
submission_locked = bool(market.get('submission_locked', False))

gen_fail_pct = int(round(get_rd_fail_rate(market, 'gen') * 100))
mid_fail_pct = int(round(get_rd_fail_rate(market, 'mid') * 100))
adv_fail_pct = int(round(get_rd_fail_rate(market, 'adv') * 100))

gen_great_pct = int(round(get_rd_great_rate(market, 'gen') * 100))
mid_great_pct = int(round(get_rd_great_rate(market, 'mid') * 100))
adv_great_pct = int(round(get_rd_great_rate(market, 'adv') * 100))

gen_carry_pct = int(round(get_share_carryover_rate(market, 'gen') * 100))
mid_carry_pct = int(round(get_share_carryover_rate(market, 'mid') * 100))
adv_carry_pct = int(round(get_share_carryover_rate(market, 'adv') * 100))

coe_pct = int(round(get_cost_of_equity(market) * 100))
max_debt_limit = get_max_debt_limit(market)

st.sidebar.title("ログイン")
user_role = st.sidebar.radio("モード選択", ["プレイヤー (各チーム)", "ギャラリー (観戦・閲覧)", "ゲーム管理者"])
st.sidebar.markdown("---")
st.sidebar.caption("💡 金額の単位はすべて **千円** です。ルール詳細は「📖 公式ルールガイド」タブで確認できます。")

# =============================================================================
# ▼ プレイヤーモード
# =============================================================================
if user_role == "プレイヤー (各チーム)":
    selected_team = st.sidebar.selectbox("担当チームを選択", active_teams_list)
    team_data = get_team_data(selected_team)

    if not team_data:
        st.error(f"チームデータ（{selected_team}）がデータベースに存在しません。管理者へ連絡してください。")
        st.stop()

    entered_pin = st.sidebar.text_input("チームPIN (4桁)", type="password")
    if entered_pin != str(team_data.get('pin', '')):
        render_login_banner("👈 左側のサイドバーから担当チームを選択し、4桁のチームPINを入力してログインしてください（観戦のみの場合は「ギャラリー」を選択）。")
        st.stop()

    seen_turn_key = f"last_seen_turn_{selected_team}"
    if seen_turn_key in st.session_state and st.session_state[seen_turn_key] < current_turn:
        st.success(f"📢 第 {current_turn - 1} 期の決算が完了し、第 {current_turn} 期が開始されました！下のレポートで企業価値とR&D結果を確認してください。")
    st.session_state[seen_turn_key] = current_turn

    if "player_flash" in st.session_state:
        msg_type, msg_text = st.session_state.pop("player_flash")
        if msg_type == "success":
            st.success(msg_text)
        else:
            st.error(msg_text)

    current_company_name = str(team_data.get('company_name', '')).strip()
    current_members = get_team_members(team_data)

    col_hdr, col_ref = st.columns([4, 1])
    with col_hdr:
        st.title(f"🏢 {selected_team} - 第 {current_turn} 期 経営ダッシュボード")
        st.caption("※金額の単位はすべて **千円** です（例：100,000 千円 ＝ 1億円）。")
    with col_ref:
        st.markdown("<div style='padding-top: 18px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 最新状態に更新", use_container_width=True):
            st.rerun()

    # --- 会社プロフィール（会社名・社員1〜社員5）入力エリア ---
    with st.expander(
        "🪪 会社プロフィール設定（会社名・社員1〜社員5）",
        expanded=(not bool(current_company_name))
    ):
        with st.form(f"profile_form_{selected_team}"):
            comp_input = st.text_input(
                "会社名（企業価値・利益剰余金のランキングおよび参加者名簿に表示されます）",
                value=current_company_name,
                placeholder="例：早稲田セミコンダクター株式会社"
            )
            mc1, mc2, mc3, mc4, mc5 = st.columns(5)
            m1_in = mc1.text_input("社員1", value=current_members[0], placeholder="氏名")
            m2_in = mc2.text_input("社員2", value=current_members[1], placeholder="氏名")
            m3_in = mc3.text_input("社員3", value=current_members[2], placeholder="氏名")
            m4_in = mc4.text_input("社員4", value=current_members[3], placeholder="氏名")
            m5_in = mc5.text_input("社員5", value=current_members[4], placeholder="氏名")

            if st.form_submit_button("会社プロフィールを保存する"):
                try:
                    db.collection('teams').document(selected_team).update({
                        'company_name': comp_input.strip(),
                        'members': [m1_in.strip(), m2_in.strip(), m3_in.strip(), m4_in.strip(), m5_in.strip()]
                    })
                    st.session_state["player_flash"] = ("success", "会社名と社員名を保存しました。")
                except Exception as e:
                    st.session_state["player_flash"] = ("error", f"保存に失敗しました: {e}")
                st.rerun()

    team_version = safe_int(team_data.get('decision_version', 0))
    submitted_this_turn = is_submitted_for_turn(team_data, current_turn)

    if submission_locked:
        st.warning("🔒 現在、管理者により今期の受付が締め切られています（決算処理待ち）。提出・変更はできません。")

    if not submitted_this_turn:
        if not submission_locked:
            st.info(f"第 {current_turn} 期の意思決定を入力し、「提出」を押してください（金額単位：千円）。")

        prev_dec = (team_data.get('current_decision') or {}) if team_data.get('decision_turn') == current_turn else {}

        em_debt_now = safe_float(team_data.get('emergency_debt', 0))
        normal_debt_now = safe_float(team_data.get('debt', 0))
        total_debt_now = normal_debt_now + em_debt_now
        max_repay = int(math.ceil(max(0.0, total_debt_now)))
        max_new_borrow = max(0, int(math.floor(max_debt_limit - total_debt_now)))
        default_borrowing = clamp(safe_int(prev_dec.get('borrowing', 0)), -max_repay, max_new_borrow)

        with st.form(f"decision_form_{selected_team}_s{current_session_id}_t{current_turn}_v{team_version}"):
            st.subheader("💰 財務・借入（単位：千円）")
            if em_debt_now >= 0.5:
                st.error(f"⚠️ 警告: 緊急借入金（年利20%）が {fmt_int_clean(em_debt_now)} 千円 あります。新規借入にマイナスを入力して優先返済してください。")
            st.caption(
                f"現在の借入残高：通常借入 {fmt_int_clean(normal_debt_now)} 千円 ／ 緊急借入 {fmt_int_clean(em_debt_now)} 千円"
                f"（借入上限：{max_debt_limit:,.0f} 千円 ＝ {max_debt_limit/100000:.1f}億円 ／ "
                f"新規借入可能枠：{max_new_borrow:,.0f} 千円 ／ 返済上限：{max_repay:,.0f} 千円）"
            )
            if max_repay == 0 and max_new_borrow == 0:
                st.info("現在の借入上限が 0 千円のため、新規借入はできません。")
                borrowing = 0
            else:
                borrowing = st.number_input(
                    "新規借入額 [千円] (返済する場合はマイナス)",
                    min_value=-max_repay,
                    max_value=max_new_borrow,
                    value=default_borrowing,
                    step=10000
                )

            c_gen, c_mid, c_adv = st.columns(3)

            with c_gen:
                st.markdown("### 📦 汎用品 (Generic)")
                max_gen_fire = max(0, safe_int(team_data.get('gen_engineers', 0)))
                gen_invest = st.number_input("[汎用] 設備投資額 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('gen_invest', 0))), step=1000)
                gen_mat = st.number_input(f"[汎用] 材料発注数 [個]（単価 {safe_int(m_param(market, 'gen_mat_price'))}千円）", min_value=0, value=max(0, safe_int(prev_dec.get('gen_mat', 0))), step=100)
                gen_hire = st.number_input("[汎用] 新規採用人数 [人]", min_value=0, value=max(0, safe_int(prev_dec.get('gen_hire', 0))), step=1)
                gen_fire = st.number_input("[汎用] 解雇人数 [人]", min_value=0, max_value=max_gen_fire, value=clamp(safe_int(prev_dec.get('gen_fire', 0)), 0, max_gen_fire), step=1, disabled=(max_gen_fire == 0))
                gen_price = st.number_input(f"[汎用] 販売単価 [千円]（規制 {safe_int(m_param(market, 'gen_dumping_limit'))}〜{safe_int(m_param(market, 'gen_high_price_limit'))}）", min_value=1, value=max(1, safe_int(prev_dec.get('gen_price', 20), 20)), step=1)
                gen_sga = st.number_input("[汎用] 広告・営業費 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('gen_sga', 1000), 1000)), step=500)
                gen_rd = st.number_input("[汎用] 研究開発費 (R&D) [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('gen_rd', 0))), step=1000)
                st.caption(f"🧪 R&D確率：失敗 **{gen_fail_pct}%** ／ 大成功(3倍) **{gen_great_pct}%**")
                st.caption(f"🏷️ 前期シェア維持率：**{gen_carry_pct}%**（自社前期：{safe_float(team_data.get('gen_prev_share', 0.0))*100:.1f}%）")

            with c_mid:
                st.markdown("### 🚙 中間品 (Middle)")
                max_mid_fire = max(0, safe_int(team_data.get('mid_engineers', 0)))
                mid_invest = st.number_input("[中間] 設備投資額 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('mid_invest', 0))), step=1000)
                mid_mat = st.number_input(f"[中間] 材料発注数 [個]（単価 {safe_int(m_param(market, 'mid_mat_price'))}千円）", min_value=0, value=max(0, safe_int(prev_dec.get('mid_mat', 0))), step=100)
                mid_hire = st.number_input("[中間] 新規採用人数 [人]", min_value=0, value=max(0, safe_int(prev_dec.get('mid_hire', 0))), step=1)
                mid_fire = st.number_input("[中間] 解雇人数 [人]", min_value=0, max_value=max_mid_fire, value=clamp(safe_int(prev_dec.get('mid_fire', 0)), 0, max_mid_fire), step=1, disabled=(max_mid_fire == 0))
                mid_price = st.number_input(f"[中間] 販売単価 [千円]（規制 {safe_int(m_param(market, 'mid_dumping_limit'))}〜{safe_int(m_param(market, 'mid_high_price_limit'))}）", min_value=1, value=max(1, safe_int(prev_dec.get('mid_price', 50), 50)), step=1)
                mid_sga = st.number_input("[中間] 広告・営業費 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('mid_sga', 1500), 1500)), step=500)
                mid_rd = st.number_input("[中間] 研究開発費 (R&D) [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('mid_rd', 0))), step=1000)
                st.caption(f"🧪 R&D確率：失敗 **{mid_fail_pct}%** ／ 大成功(3倍) **{mid_great_pct}%**")
                st.caption(f"🏷️ 前期シェア維持率：**{mid_carry_pct}%**（自社前期：{safe_float(team_data.get('mid_prev_share', 0.0))*100:.1f}%）")

            with c_adv:
                st.markdown("### 🚀 先端品 (Advanced)")
                max_adv_fire = max(0, safe_int(team_data.get('adv_engineers', 0)))
                adv_invest = st.number_input("[先端] 設備投資額 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('adv_invest', 0))), step=1000)
                adv_mat = st.number_input(f"[先端] 材料発注数 [個]（単価 {safe_int(m_param(market, 'adv_mat_price'))}千円）", min_value=0, value=max(0, safe_int(prev_dec.get('adv_mat', 0))), step=100)
                adv_hire = st.number_input("[先端] 新規採用人数 [人]", min_value=0, value=max(0, safe_int(prev_dec.get('adv_hire', 0))), step=1)
                adv_fire = st.number_input("[先端] 解雇人数 [人]", min_value=0, max_value=max_adv_fire, value=clamp(safe_int(prev_dec.get('adv_fire', 0)), 0, max_adv_fire), step=1, disabled=(max_adv_fire == 0))
                adv_price = st.number_input(f"[先端] 販売単価 [千円]（規制 {safe_int(m_param(market, 'adv_dumping_limit'))}〜{safe_int(m_param(market, 'adv_high_price_limit'))}）", min_value=1, value=max(1, safe_int(prev_dec.get('adv_price', 80), 80)), step=1)
                adv_sga = st.number_input("[先端] 広告・営業費 [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('adv_sga', 2000), 2000)), step=500)
                adv_rd = st.number_input("[先端] 研究開発費 (R&D) [千円]", min_value=0, value=max(0, safe_int(prev_dec.get('adv_rd', 0))), step=1000)
                st.caption(f"🧪 R&D確率：失敗 **{adv_fail_pct}%** ／ 大成功(3倍) **{adv_great_pct}%**")
                st.caption(f"🏷️ 前期シェア維持率：**{adv_carry_pct}%**（自社前期：{safe_float(team_data.get('adv_prev_share', 0.0))*100:.1f}%）")

            if st.form_submit_button("意思決定を提出する", disabled=submission_locked):
                decision_payload = {
                    'borrowing': borrowing,
                    'gen_invest': gen_invest, 'gen_mat': gen_mat, 'gen_hire': gen_hire, 'gen_fire': gen_fire, 'gen_price': gen_price, 'gen_sga': gen_sga, 'gen_rd': gen_rd,
                    'mid_invest': mid_invest, 'mid_mat': mid_mat, 'mid_hire': mid_hire, 'mid_fire': mid_fire, 'mid_price': mid_price, 'mid_sga': mid_sga, 'mid_rd': mid_rd,
                    'adv_invest': adv_invest, 'adv_mat': adv_mat, 'adv_hire': adv_hire, 'adv_fire': adv_fire, 'adv_price': adv_price, 'adv_sga': adv_sga, 'adv_rd': adv_rd
                }
                try:
                    ok, msg = tx_submit_decision(
                        db.transaction(),
                        db.collection('market_state').document('current'),
                        db.collection('teams').document(selected_team),
                        current_session_id,
                        current_turn,
                        team_version,
                        decision_payload
                    )
                    st.session_state["player_flash"] = ("success" if ok else "error", msg)
                except Exception as e:
                    st.session_state["player_flash"] = ("error", f"送信中に通信エラーが発生しました。再試行してください: {e}")
                st.rerun()
    else:
        updated_str = team_data.get('decision_updated_at', '記録なし')
        st.success(f"✅ 第 {current_turn} 期の意思決定を提出済みです（受理時刻: {updated_str} / 版: v{team_version}）。管理者の決算実行をお待ちください。")

        saved_dec = team_data.get('current_decision') or {}
        with st.expander("📋 提出済みの意思決定内容を確認する（金額単位：千円）", expanded=True):
            st.markdown(f"**新規借入（返済はマイナス）**: {fmt_int_clean(saved_dec.get('borrowing', 0))} 千円")
            df_saved = pd.DataFrame({
                "項目": ["設備投資額", "材料発注数", "新規採用人数", "解雇人数", "販売単価", "広告・営業費", "研究開発費 (R&D)"],
                "汎用品": [
                    f"{fmt_int_clean(saved_dec.get('gen_invest', 0))} 千円", f"{safe_int(saved_dec.get('gen_mat', 0)):,.0f} 個",
                    f"{safe_int(saved_dec.get('gen_hire', 0)):,.0f} 人", f"{safe_int(saved_dec.get('gen_fire', 0)):,.0f} 人",
                    f"{fmt_int_clean(saved_dec.get('gen_price', 0))} 千円", f"{fmt_int_clean(saved_dec.get('gen_sga', 0))} 千円", f"{fmt_int_clean(saved_dec.get('gen_rd', 0))} 千円"
                ],
                "中間品": [
                    f"{fmt_int_clean(saved_dec.get('mid_invest', 0))} 千円", f"{safe_int(saved_dec.get('mid_mat', 0)):,.0f} 個",
                    f"{safe_int(saved_dec.get('mid_hire', 0)):,.0f} 人", f"{safe_int(saved_dec.get('mid_fire', 0)):,.0f} 人",
                    f"{fmt_int_clean(saved_dec.get('mid_price', 0))} 千円", f"{fmt_int_clean(saved_dec.get('mid_sga', 0))} 千円", f"{fmt_int_clean(saved_dec.get('mid_rd', 0))} 千円"
                ],
                "先端品": [
                    f"{fmt_int_clean(saved_dec.get('adv_invest', 0))} 千円", f"{safe_int(saved_dec.get('adv_mat', 0)):,.0f} 個",
                    f"{safe_int(saved_dec.get('adv_hire', 0)):,.0f} 人", f"{safe_int(saved_dec.get('adv_fire', 0)):,.0f} 人",
                    f"{fmt_int_clean(saved_dec.get('adv_price', 0))} 千円", f"{fmt_int_clean(saved_dec.get('adv_sga', 0))} 千円", f"{fmt_int_clean(saved_dec.get('adv_rd', 0))} 千円"
                ]
            })
            st.dataframe(df_saved, use_container_width=True, hide_index=True)

        if st.button("提出を取り消す（修正する）", disabled=submission_locked):
            try:
                ok, msg = tx_cancel_decision(
                    db.transaction(),
                    db.collection('market_state').document('current'),
                    db.collection('teams').document(selected_team),
                    current_session_id,
                    current_turn,
                    team_version
                )
                st.session_state["player_flash"] = ("success" if ok else "error", msg)
            except Exception as e:
                st.session_state["player_flash"] = ("error", f"取消中に通信エラーが発生しました: {e}")
            st.rerun()

    st.markdown("---")
    all_teams_cache = get_all_teams(active_teams_list)
    history = team_data.get('history') or {}
    available_turns = sorted([int(k) for k in history.keys() if str(k).isdigit()], reverse=True)

    if current_turn > 1 and available_turns:
        col_title, col_sel = st.columns([3, 1])
        with col_sel:
            selected_turn_int = st.selectbox(
                "📅 閲覧する期を選択",
                available_turns,
                format_func=lambda x: f"第 {x} 期" + (" (最新)" if x == current_turn - 1 else ""),
                key=f"player_turn_sel_{selected_team}"
            )
        selected_turn = str(selected_turn_int)
        is_latest_turn = (selected_turn_int == current_turn - 1)
        res = history[selected_turn]
        bs = get_bs_snapshot(team_data, res, is_latest_turn)
        val = get_valuation_metrics(team_data, res, is_latest_turn)

        with col_title:
            st.subheader(f"📊 第 {selected_turn} 期 業績・企業価値レポート")

        end_eq_ratio_val = safe_float(res.get('end_equity_ratio', res.get('equity_ratio', 0)))
        beg_eq_ratio_val = res.get('beg_equity_ratio', None)

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("🏆 企業価値 (最終スコア)", f"{fmt_int_clean(val['corporate_value'])} 千円")
        m2.metric("期末 純資産簿価", f"{fmt_int_clean(val['net_assets'])} 千円")
        m3.metric("期末 現預金残高", f"{fmt_int_clean(bs['cash'])} 千円")
        eq_ratio_str = "0.0% (債務超過)" if bs['net_assets'] < 0 else f"{end_eq_ratio_val:.1f}%"
        m4.metric("期末 自己資本比率", eq_ratio_str)
        ir_delta = f"期首比率 {safe_float(beg_eq_ratio_val):.1f}% 基準" if beg_eq_ratio_val is not None else None
        m5.metric("当期 適用金利", f"{safe_float(res.get('interest_rate', 0)) * 100:.1f}%", delta=ir_delta, delta_color="off")

        with st.expander(f"💎 第 {selected_turn} 期 企業価値（株主資本価値）の算定内訳を見る", expanded=True):
            v1, v2, v3, v4 = st.columns(4)
            v1.metric("① 期末 純資産簿価", f"{fmt_int_clean(val['net_assets'])} 千円")
            v2.metric("② 未認識の無形資産", f"{fmt_int_clean(val['total_intangible'])} 千円")
            v3.metric("③ のれん価値 (超過成長PV)", f"{fmt_int_clean(val['goodwill'])} 千円")
            v4.metric(
                "調整後ROE / 3年後予想(調整後)",
                f"{val['adj_roe'] * 100:.1f}%",
                delta=f"前期比 {val['delta_roe'] * 100:+.1f}%pt ／ 3年後 {fmt_int_clean(val['proj_net_assets_3y'])} 千円",
                delta_color="off"
            )
            st.caption(
                f"※のれん価値は、調整後純資産（期末純資産＋未認識無形資産＝{fmt_int_clean(val['adj_net_assets'])} 千円）と調整後利益（当期純利益＋R&D費用−無形資産陳腐化額＝{fmt_int_clean(val['adj_net_income'])} 千円）から算出した"
                f"調整後ROE（{val['adj_roe']*100:.1f}%）と前期比成長幅（{val['delta_roe']*100:+.1f}%pt）をもとに3年後の調整後純資産を推計し、"
                f"資本コスト（{val['cost_of_equity']*100:.0f}%）を上回る（または下回る）超過成長分を現在価値に割り引いて算定しています（二重計上を排除）。"
            )

        st.markdown(f"**🧪 第 {selected_turn} 期 研究開発（R&D）判定結果**")
        rc1, rc2, rc3 = st.columns(3)
        for col_obj, seg, label in [(rc1, 'gen', '📦 汎用品'), (rc2, 'mid', '🚙 中間品'), (rc3, 'adv', '🚀 先端品')]:
            rd_val = safe_float(res.get(f'{seg}_rd_exp', 0))
            rd_label, rd_eff = format_rd_status(res, seg)
            f_pct = int(round(safe_float(res.get(f'{seg}_rd_fail_rate'), DEFAULT_RD_FAIL_RATES[seg]) * 100))
            g_pct = int(round(safe_float(res.get(f'{seg}_rd_great_rate'), DEFAULT_RD_GREAT_RATES[seg]) * 100))
            with col_obj:
                if rd_label == "🌟 大成功 (3倍)":
                    st.success(f"**{label}：{rd_label}！**\n\nブレークスルー達成！投資 {fmt_int_clean(rd_val)} 千円 → 無形資産に **+{fmt_int_clean(rd_eff)} 千円** 蓄積（大成功率 {g_pct}%）")
                elif rd_label == "✅ 成功":
                    st.success(f"**{label}：{rd_label}**\n\n投資 {fmt_int_clean(rd_val)} 千円 → 無形資産に **+{fmt_int_clean(rd_eff)} 千円** 蓄積（失敗率 {f_pct}% / 大成功率 {g_pct}%）")
                elif rd_label == "💥 失敗":
                    st.error(f"**{label}：{rd_label}**\n\n投資 {fmt_int_clean(rd_val)} 千円 は不発 → 無形資産加算 **0 千円**（失敗率 {f_pct}%）")
                else:
                    st.info(f"**{label}：{rd_label}**\n\n当期のR&D投資なし（失敗率 {f_pct}% / 大成功率 {g_pct}%）")

        tab_fs, tab_seg, tab_intel, tab_others, tab_roster, tab_rules = st.tabs([
            "📑 自社 財務諸表",
            "🧩 自社 セグメント別管理会計",
            "🕵️ 競合インテリジェンス情報",
            "📄 他社 個別財務諸表",
            "👥 会社名・参加者名簿",
            "📖 公式ルールガイド"
        ])

        with tab_fs:
            col_pl, col_bs = st.columns(2)
            with col_pl:
                st.markdown(f"**損益計算書 (P/L) - 第 {selected_turn} 期（単位：千円）**")
                prod_val_loss_pl = safe_float(res.get('prod_valuation_loss', res.get('valuation_loss', 0)))
                df_pl = pd.DataFrame({
                    "科目": ["売上高", "売上原価", "売上総利益", "広告・営業費 (SGA)", "研究開発費 (R&D)", "営業利益", "支払利息", "製品評価損", "税引前当期純利益", "法人税等 (40%)", "当期純利益"],
                    "金額 (千円)": [
                        safe_float(res.get('revenue', 0)), safe_float(res.get('cogs', 0)),
                        safe_float(res.get('gross_profit', 0)), safe_float(res.get('sga', 0)),
                        safe_float(res.get('rd_exp', 0)), safe_float(res.get('op_profit', 0)),
                        safe_float(res.get('interest_exp', 0)), prod_val_loss_pl,
                        safe_float(res.get('pre_tax_income', 0)), safe_float(res.get('tax', 0)),
                        safe_float(res.get('net_income', 0))
                    ]
                })
                st.dataframe(style_single_pl(df_pl), use_container_width=True, hide_index=True)
                st.caption("※材料評価損は製造原価報告書（C/R）を通じて当期製品製造原価に算入されています。生産ゼロ時の遊休製造費用は売上原価に直接計上されます。")

            with col_bs:
                st.markdown(f"**貸借対照表 (B/S) - 第 {selected_turn} 期末（単位：千円）**")
                df_bs = pd.DataFrame({
                    "科目": ["現預金", "材料在庫", "製品在庫", "設備(簿価)", "【資産合計】", "通常借入金", "緊急借入金 (20%)", "【負債合計】", "資本金", "利益剰余金", "【純資産合計】"],
                    "金額 (千円)": [
                        bs['cash'], bs['mat_inv'], bs['prod_inv'], bs['equip_val'], bs['total_assets'],
                        bs['debt'], bs['em_debt'], bs['total_liab'], bs['capital'], bs['re'], bs['net_assets']
                    ]
                })
                st.dataframe(style_single_bs(df_bs), use_container_width=True, hide_index=True)
                st.caption(
                    f"※【参考・帳簿外】未認識無形資産: {fmt_int_clean(val['total_intangible'])} 千円 ／ "
                    f"のれん価値: {fmt_int_clean(val['goodwill'])} 千円 ／ 企業価値: {fmt_int_clean(val['corporate_value'])} 千円"
                )

        with tab_seg:
            st.markdown(f"### ① セグメント別 損益・販売実績 (第 {selected_turn} 期 / 金額単位：千円)")
            c_seg1, c_seg2, c_seg3 = st.columns(3)

            def create_seg_pl_df(seg):
                rev = safe_float(res.get(f'{seg}_revenue', 0))
                cogs = safe_float(res.get(f'{seg}_cogs', 0))
                gp = rev - cogs
                sga = safe_float(res.get(f'{seg}_sga_exp', 0))
                rd = safe_float(res.get(f'{seg}_rd_exp', 0))
                rd_label, _ = format_rd_status(res, seg)
                seg_profit = gp - sga - rd
                prev_sh = safe_float(res.get(f'{seg}_prev_share_used', 0.0)) * 100.0
                curr_sh = safe_float(res.get(f'{seg}_market_share', 0.0)) * 100.0
                return pd.DataFrame({
                    "項目": [
                        "販売単価", "前期 市場シェア", "割当需要 (潜在)", "販売数量", "当期 市場シェア (実績)",
                        "売上高", "売上原価 (遊休費用込)", "売上総利益", "広告・営業費", "研究開発費 (R&D)",
                        "R&D 判定結果", "【セグメント利益】"
                    ],
                    "実績": [
                        f"{fmt_int_clean(res.get(f'{seg}_price', 0))} 千円",
                        f"{prev_sh:.1f}%",
                        f"{safe_int(res.get(f'{seg}_alloc_demand', 0)):,.0f} 個",
                        f"{safe_int(res.get(f'{seg}_sales_qty', 0)):,.0f} 個",
                        f"{curr_sh:.1f}%",
                        f"{fmt_int_clean(rev)} 千円",
                        f"{fmt_int_clean(cogs)} 千円",
                        f"{fmt_int_clean(gp)} 千円",
                        f"{fmt_int_clean(sga)} 千円",
                        f"{fmt_int_clean(rd)} 千円",
                        rd_label,
                        f"{fmt_int_clean(seg_profit)} 千円"
                    ]
                })

            with c_seg1:
                st.markdown("📦 **汎用品**")
                st.dataframe(create_seg_pl_df('gen'), use_container_width=True, hide_index=True)
            with c_seg2:
                st.markdown("🚙 **中間品**")
                st.dataframe(create_seg_pl_df('mid'), use_container_width=True, hide_index=True)
            with c_seg3:
                st.markdown("🚀 **先端品**")
                st.dataframe(create_seg_pl_df('adv'), use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown(f"### ② セグメント別 在庫・生産・リソース実績 (第 {selected_turn} 期 / 金額単位：千円)")
            c_inv1, c_inv2, c_inv3 = st.columns(3)

            def create_inv_intel_df(seg):
                prod_qty = safe_int(res.get(f'{seg}_prod_mfg_qty', 0))
                mfg_cost = safe_float(res.get(f'{seg}_mfg_cost', 0))
                unit_mfg = (mfg_cost / prod_qty) if prod_qty > 0 else 0.0
                idle_cost = safe_float(res.get(f'{seg}_idle_mfg_cost', 0))
                completed_mfg_val = 0.0 if prod_qty == 0 else mfg_cost
                sales_cogs_val = safe_float(res.get(f'{seg}_cogs', 0)) - idle_cost
                return pd.DataFrame({
                    "項目": [
                        "【材料】期首在庫", "【材料】当期仕入", "【材料】当期消費", "【材料】評価損 (製造原価算入)", "【材料】期末在庫 (評価損後)",
                        "【製品】期首在庫", "【製品】当期完成", "【製品】当期販売", "【製品】評価損 (P/L計上)", "【製品】期末在庫 (評価損後)",
                        "遊休製造費用 (生産ゼロ時)", "当期 製造単価", "期末 技術者数", "期末 設備簿価"
                    ],
                    "数量 / 金額": [
                        f"{safe_int(res.get(f'{seg}_mat_beg_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_mat_beg', 0))} 千円",
                        f"{safe_int(res.get(f'{seg}_mat_purchase_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_mat_purchase', 0))} 千円",
                        f"{safe_int(res.get(f'{seg}_mat_used_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_mat_used', 0))} 千円",
                        f"{fmt_int_clean(res.get(f'{seg}_mat_val_loss', 0))} 千円",
                        f"{safe_int(res.get(f'{seg}_mat_end_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_mat_end_after_loss', res.get(f'{seg}_mat_end', 0)))} 千円",
                        f"{safe_int(res.get(f'{seg}_prod_beg_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_prod_beg_val', 0))} 千円",
                        f"{prod_qty:,.0f} 個 / {fmt_int_clean(completed_mfg_val)} 千円",
                        f"{safe_int(res.get(f'{seg}_sales_qty', 0)):,.0f} 個 / {fmt_int_clean(sales_cogs_val)} 千円",
                        f"{fmt_int_clean(res.get(f'{seg}_prod_val_loss', 0))} 千円",
                        f"{safe_int(res.get(f'{seg}_prod_end_qty', 0)):,.0f} 個 / {fmt_int_clean(res.get(f'{seg}_prod_end_val', 0))} 千円",
                        f"{fmt_int_clean(idle_cost)} 千円",
                        f"{unit_mfg:,.1f} 千円 / 個",
                        f"{safe_int(res.get(f'{seg}_end_engineers', 0)):,.0f} 人",
                        f"{fmt_int_clean(res.get(f'{seg}_end_equip_val', 0))} 千円"
                    ]
                })

            with c_inv1:
                st.markdown("📦 **汎用品**")
                st.dataframe(create_inv_intel_df('gen'), use_container_width=True, hide_index=True)
            with c_inv2:
                st.markdown("🚙 **中間品**")
                st.dataframe(create_inv_intel_df('mid'), use_container_width=True, hide_index=True)
            with c_inv3:
                st.markdown("🚀 **先端品**")
                st.dataframe(create_inv_intel_df('adv'), use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown(f"### ③ セグメント別 製造原価報告書 (C/R) (第 {selected_turn} 期 / 単位：千円)")
            c_cr1, c_cr2, c_cr3 = st.columns(3)

            def create_cr_df(seg):
                return pd.DataFrame({
                    "科目": [
                        "期首材料棚卸高", "当期材料仕入高", "期末材料棚卸高 (評価損前)",
                        "【当期材料費】", "【当期労務費】", "【当期経費(償却費)】",
                        "【材料評価損】", "当期総製造費用"
                    ],
                    "金額 (千円)": [
                        safe_float(res.get(f'{seg}_mat_beg', 0)),
                        safe_float(res.get(f'{seg}_mat_purchase', 0)),
                        safe_float(res.get(f'{seg}_mat_end', 0)),
                        safe_float(res.get(f'{seg}_mat_used', 0)),
                        safe_float(res.get(f'{seg}_labor', 0)),
                        safe_float(res.get(f'{seg}_dep', 0)),
                        safe_float(res.get(f'{seg}_mat_val_loss', 0)),
                        safe_float(res.get(f'{seg}_mfg_cost', 0))
                    ]
                })

            with c_cr1:
                st.markdown("📦 **汎用品**")
                st.dataframe(create_cr_df('gen').style.format({"金額 (千円)": fmt_int_clean}), use_container_width=True, hide_index=True)
            with c_cr2:
                st.markdown("🚙 **中間品**")
                st.dataframe(create_cr_df('mid').style.format({"金額 (千円)": fmt_int_clean}), use_container_width=True, hide_index=True)
            with c_cr3:
                st.markdown("🚀 **先端品**")
                st.dataframe(create_cr_df('adv').style.format({"金額 (千円)": fmt_int_clean}), use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown(f"### ④ 帳簿外 無形資産レポート (オフバランス技術・ブランド資産) (第 {selected_turn} 期 / 単位：千円)")
            st.caption("※貸借対照表（B/S）には計上されませんが、市場での競争力および企業価値（株主資本価値）に直接加算されます。毎期20%ずつ陳腐化し、R&Dは大成功で3倍、失敗で 0 千円となります。")
            c_int1, c_int2, c_int3 = st.columns(3)

            def create_intangible_df(seg):
                rd_label, rd_eff = format_rd_status(res, seg)
                return pd.DataFrame({
                    "項目": [
                        "期首 無形資産残高",
                        "当期 陳腐化 (▲20%)",
                        "当期 研究開発費 (P/L費用)",
                        "R&D 判定結果",
                        "当期 無形資産加算額",
                        "【期末 無形資産残高】"
                    ],
                    "実績": [
                        f"{fmt_int_clean(res.get(f'{seg}_intangible_beg', 0))} 千円",
                        f"{fmt_int_clean(-safe_float(res.get(f'{seg}_intangible_decay', 0)))} 千円",
                        f"{fmt_int_clean(res.get(f'{seg}_rd_exp', 0))} 千円",
                        rd_label,
                        f"{fmt_int_clean(rd_eff)} 千円",
                        f"{fmt_int_clean(res.get(f'{seg}_intangible_end', 0))} 千円"
                    ]
                })

            with c_int1:
                st.markdown("📦 **汎用品**")
                st.dataframe(create_intangible_df('gen'), use_container_width=True, hide_index=True)
            with c_int2:
                st.markdown("🚙 **中間品**")
                st.dataframe(create_intangible_df('mid'), use_container_width=True, hide_index=True)
            with c_int3:
                st.markdown("🚀 **先端品**")
                st.dataframe(create_intangible_df('adv'), use_container_width=True, hide_index=True)

        with tab_intel:
            st.markdown(f"### 🕵️ 競合インテリジェンス情報（全参加チーム詳細データ - 第 {selected_turn} 期）")
            st.caption("公開財務諸表（IR情報）を超えた、業界全体の企業価値・損益・財務・セグメント別詳細データです。次期の価格設定や投資判断にご活用ください。")
            render_all_teams_intelligence(
                all_teams_cache,
                current_turn,
                selected_turn,
                is_latest_turn,
                key_prefix=f"player_{selected_team}"
            )

        with tab_others:
            st.markdown(f"**他チームの個別財務諸表閲覧 (IR情報) - 第 {selected_turn} 期（単位：千円）**")
            other_teams = [t for t in active_teams_list if t != selected_team]
            if other_teams:
                target_team = st.selectbox("閲覧したいチームを選択", other_teams, key=f"player_other_sel_{selected_team}")
                render_single_team_fs(target_team, all_teams_cache.get(target_team, {}), selected_turn, is_latest_turn)
            else:
                st.info("他の参加チームがありません。")

        with tab_roster:
            st.markdown("### 👥 参加チーム・会社名・参加者名簿一覧")
            render_team_roster(active_teams_list, all_teams_cache)

        with tab_rules:
            render_rule_guide(market)
    else:
        tab_roster_t1, tab_rules_t1 = st.tabs(["👥 会社名・参加者名簿", "📖 公式ルールガイド"])
        with tab_roster_t1:
            st.markdown("### 👥 参加チーム・会社名・参加者名簿一覧")
            render_team_roster(active_teams_list, all_teams_cache)
        with tab_rules_t1:
            render_rule_guide(market)

# =============================================================================
# ▼ ギャラリーモード（パスワード不要・観戦・閲覧専用）
# =============================================================================
elif user_role == "ギャラリー (観戦・閲覧)":
    all_teams_data = get_all_teams(active_teams_list)

    col_ghdr, col_gref = st.columns([4, 1])
    with col_ghdr:
        st.title(f"👀 ギャラリーモード（観戦・閲覧専用） - 第 {current_turn} 期")
        st.caption("※パスワード不要でゲームの進行状況と各チームの財務諸表・ランキング・参加者名簿を閲覧できます（金額単位：千円）。")
    with col_gref:
        st.markdown("<div style='padding-top: 18px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 最新状態に更新", use_container_width=True, key="gallery_refresh"):
            st.rerun()

    status_items = []
    submitted_cnt = 0
    for t_name in active_teams_list:
        td = all_teams_data.get(t_name)
        if td:
            sub = is_submitted_for_turn(td, current_turn)
            if sub:
                submitted_cnt += 1
            status_items.append(f"**{t_name}**: {'✅' if sub else '⏳'}")
        else:
            status_items.append(f"**{t_name}**: ❌")
    lock_badge = "🔒 受付締切中（決算待ち）" if submission_locked else "🟢 意思決定 受付中"
    st.markdown(f"**第 {current_turn} 期 進行状況（{submitted_cnt} / {len(active_teams_list)} チーム提出済 ｜ {lock_badge}）**")
    st.markdown(" | ".join(status_items))
    st.markdown("---")

    if current_turn > 1:
        gal_available_turns = list(range(current_turn - 1, 0, -1))
        col_gtitle, col_gsel = st.columns([3, 1])
        with col_gsel:
            gal_turn_int = st.selectbox(
                "📅 閲覧する期を選択",
                gal_available_turns,
                format_func=lambda x: f"第 {x} 期" + (" (最新)" if x == current_turn - 1 else ""),
                key="gallery_turn_sel"
            )
        view_t = str(gal_turn_int)
        is_gal_latest = (gal_turn_int == current_turn - 1)

        with col_gtitle:
            st.subheader(f"📊 第 {view_t} 期 公開業績レポート")

        g_tab_all, g_tab_indiv, g_tab_roster, g_tab_rules = st.tabs([
            "🏆 全チーム ランキング & 業績一覧",
            "📄 各チーム 個別財務諸表 (P/L・B/S)",
            "👥 会社名・参加者名簿",
            "📖 公式ルールガイド"
        ])

        with g_tab_all:
            render_all_teams_intelligence(
                all_teams_data,
                current_turn,
                view_t,
                is_gal_latest,
                key_prefix="gallery"
            )

        with g_tab_indiv:
            st.markdown(f"**チーム別 個別財務諸表閲覧 - 第 {view_t} 期（単位：千円）**")
            if active_teams_list:
                target_team = st.selectbox("閲覧したいチームを選択", active_teams_list, key="gallery_team_sel")
                render_single_team_fs(target_team, all_teams_data.get(target_team, {}), view_t, is_gal_latest)
            else:
                st.info("参加チームが設定されていません。")

        with g_tab_roster:
            st.markdown("### 👥 参加チーム・会社名・参加者名簿一覧")
            render_team_roster(active_teams_list, all_teams_data)

        with g_tab_rules:
            render_rule_guide(market)
    else:
        st.info("現在 第 1 期 が進行中です。第 1 期の決算処理が完了すると、全チームのランキングや各チームの財務諸表がここに表示されます。")
        g_tab_roster_t1, g_tab_rules_t1 = st.tabs(["👥 会社名・参加者名簿", "📖 公式ルールガイド"])
        with g_tab_roster_t1:
            st.markdown("### 👥 参加チーム・会社名・参加者名簿一覧")
            render_team_roster(active_teams_list, all_teams_data)
        with g_tab_rules_t1:
            render_rule_guide(market)

# =============================================================================
# ▼ 管理者モード
# =============================================================================
elif user_role == "ゲーム管理者":
    st.sidebar.markdown("---")
    admin_pass = st.sidebar.text_input("管理者パスワード", type="password")

    if admin_pass != get_admin_password():
        render_login_banner("👈 左側のサイドバーに管理者パスワードを入力してください。")
        st.stop()

    if "admin_flash" in st.session_state:
        msg_type, msg_text = st.session_state.pop("admin_flash")
        if msg_type == "success":
            st.success(msg_text)
        else:
            st.error(msg_text)

    st.title(f"👑 管理者ダッシュボード - 第 {current_turn} 期")
    st.caption("※金額の単位はすべて **千円** です。")
    all_teams_data = get_all_teams(active_teams_list)

    missing_teams = [t for t in active_teams_list if t not in all_teams_data]
    if missing_teams:
        st.error(f"⚠️ 参加名簿のうち以下のチームデータが欠損しています（決算不可）: {', '.join(missing_teams)}")

    st.subheader(f"各チームの提出状況（参加 {len(active_teams_list)} チーム）")
    all_submitted = (len(missing_teams) == 0)
    status_items = []
    for t_name in active_teams_list:
        if t_name in all_teams_data:
            td = all_teams_data[t_name]
            sub = is_submitted_for_turn(td, current_turn)
            status_items.append(f"**{t_name}**: {'✅' if sub else '⏳'}")
            if not sub:
                all_submitted = False
        else:
            status_items.append(f"**{t_name}**: ❌(欠損)")
            all_submitted = False
    st.markdown(" | ".join(status_items))

    col_btn1, col_btn2 = st.columns([1, 2])
    with col_btn1:
        if st.button("🔄 最新に更新", use_container_width=True):
            st.rerun()
    with col_btn2:
        if not submission_locked:
            if st.button("🔒 受付を締め切る（学生の提出・訂正をロック）", use_container_width=True):
                try:
                    db.collection('market_state').document('current').update({'submission_locked': True})
                    st.session_state["admin_flash"] = ("success", f"第 {current_turn} 期の受付を締め切りました。")
                except Exception as e:
                    st.session_state["admin_flash"] = ("error", f"更新に失敗しました: {e}")
                st.rerun()
        else:
            if st.button("🔓 受付を再開する（ロック解除）", use_container_width=True):
                try:
                    db.collection('market_state').document('current').update({'submission_locked': False})
                    st.session_state["admin_flash"] = ("success", f"第 {current_turn} 期の受付を再開しました。")
                except Exception as e:
                    st.session_state["admin_flash"] = ("error", f"更新に失敗しました: {e}")
                st.rerun()

    # --- 管理者向け：チーム・会社名・社員名簿一覧 ---
    with st.expander("👥 参加チーム・会社名・社員名簿一覧を見る"):
        render_team_roster(active_teams_list, all_teams_data)

    with st.expander("🧪 テスト用ツール（未提出チームの一括入力）"):
        st.caption("試験運転用です。未提出の参加チームすべてにランダムな意思決定データを自動入力し、提出済みにします。")
        if st.button("未提出チームにテストデータを一括入力する", disabled=submission_locked or bool(missing_teams)):
            try:
                batch = db.batch()
                is_first = (current_turn == 1)
                updated_count = 0
                ts = now_jst_str()

                for t_name in active_teams_list:
                    t_data = all_teams_data.get(t_name)
                    if not t_data or is_submitted_for_turn(t_data, current_turn):
                        continue

                    em_debt = safe_float(t_data.get('emergency_debt', 0))
                    normal_debt = safe_float(t_data.get('debt', 0))
                    avail_borrow = max(0, int(math.floor(max_debt_limit - (normal_debt + em_debt))))
                    if em_debt > 0:
                        borrowing = -int(math.ceil(em_debt))
                    else:
                        borrow_choices = [b for b in [0, 0, 10000, 20000, 50000] if b <= avail_borrow] or [0]
                        borrowing = random.choice(borrow_choices)

                    gen_invest = random.choice([10000, 15000, 20000]) if is_first else random.choice([0, 0, 5000, 10000])
                    gen_hire = random.randint(1, 3) if is_first else random.choice([0, 0, 1])
                    gen_fire = 0 if is_first or safe_int(t_data.get('gen_engineers', 0)) == 0 else random.choice([0, 0, 0, 1])
                    gen_mat = random.choice([500, 1000, 1500, 2000])
                    gen_price = random.randint(20, 45)
                    gen_sga = random.choice([1000, 1500, 2000, 3000])
                    gen_rd = random.choice([0, 0, 1000, 2000])

                    mid_invest = random.choice([0, 10000, 20000]) if is_first else random.choice([0, 0, 5000, 10000])
                    mid_hire = random.randint(0, 2) if is_first else random.choice([0, 0, 1])
                    mid_fire = 0 if is_first or safe_int(t_data.get('mid_engineers', 0)) == 0 else random.choice([0, 0, 0, 1])
                    mid_mat = random.choice([0, 500, 1000, 1500])
                    mid_price = random.randint(45, 95)
                    mid_sga = random.choice([1000, 2000, 3000, 4000])
                    mid_rd = random.choice([0, 1000, 3000, 5000])

                    adv_invest = random.choice([0, 0, 15000, 25000]) if is_first else random.choice([0, 0, 10000])
                    adv_hire = random.randint(0, 2) if is_first else random.choice([0, 0, 1])
                    adv_fire = 0 if is_first or safe_int(t_data.get('adv_engineers', 0)) == 0 else random.choice([0, 0, 0, 1])
                    adv_mat = random.choice([0, 300, 600, 1000])
                    adv_price = random.randint(90, 170)
                    adv_sga = random.choice([1500, 2500, 4000, 5000])
                    adv_rd = random.choice([0, 2000, 5000, 8000])

                    decision = {
                        'borrowing': borrowing,
                        'gen_invest': gen_invest, 'gen_mat': gen_mat, 'gen_hire': gen_hire, 'gen_fire': gen_fire, 'gen_price': gen_price, 'gen_sga': gen_sga, 'gen_rd': gen_rd,
                        'mid_invest': mid_invest, 'mid_mat': mid_mat, 'mid_hire': mid_hire, 'mid_fire': mid_fire, 'mid_price': mid_price, 'mid_sga': mid_sga, 'mid_rd': mid_rd,
                        'adv_invest': adv_invest, 'adv_mat': adv_mat, 'adv_hire': adv_hire, 'adv_fire': adv_fire, 'adv_price': adv_price, 'adv_sga': adv_sga, 'adv_rd': adv_rd
                    }
                    batch.update(db.collection('teams').document(t_name), {
                        'current_decision': decision,
                        'decision_submitted': True,
                        'decision_turn': current_turn,
                        'decision_version': safe_int(t_data.get('decision_version', 0)) + 1,
                        'decision_updated_at': ts
                    })
                    updated_count += 1

                if updated_count > 0:
                    batch.commit()
                    st.session_state["admin_flash"] = ("success", f"{updated_count} チームにテストデータを入力しました！")
                    st.rerun()
                else:
                    st.info("すでに全参加チームが提出済みです。")
            except Exception as e:
                st.error(f"テストデータ入力中にエラーが発生しました: {e}")

    st.markdown("---")

    admin_tab_main, admin_tab_rules = st.tabs(["📊 業績レポート & 環境設定", "📖 公式ルールガイド"])

    with admin_tab_main:
        if current_turn > 1:
            admin_available_turns = list(range(current_turn - 1, 0, -1))
            col_atitle, col_asel = st.columns([3, 1])
            with col_asel:
                admin_turn_int = st.selectbox(
                    "📅 閲覧する期を選択",
                    admin_available_turns,
                    format_func=lambda x: f"第 {x} 期" + (" (最新)" if x == current_turn - 1 else ""),
                    key="admin_turn_sel"
                )
            view_t = str(admin_turn_int)
            is_admin_latest = (admin_turn_int == current_turn - 1)

            with col_atitle:
                st.subheader(f"📊 第 {view_t} 期 全チーム業績レポート（インテリジェンス情報）")

            render_all_teams_intelligence(
                all_teams_data,
                current_turn,
                view_t,
                is_admin_latest,
                key_prefix="admin"
            )
            st.markdown("---")

        with st.expander("👥 参加チーム名簿の設定（デフォルト：全12チーム）"):
            st.caption("授業の参加チーム数に合わせて参加名簿を固定できます（第1期開始前に設定してください）。変更した場合は市場総需要も合わせて調整してください。")
            selected_active = st.multiselect("参加チーム", ALL_TEAM_NAMES, default=active_teams_list)
            if st.button("参加名簿を保存"):
                if len(selected_active) == 0:
                    st.error("少なくとも1チームを選択してください。")
                else:
                    try:
                        ordered = [t for t in ALL_TEAM_NAMES if t in selected_active]
                        db.collection('market_state').document('current').update({'active_teams': ordered})
                        st.session_state["admin_flash"] = ("success", f"参加名簿を更新しました（{len(ordered)} チーム）。")
                    except Exception as e:
                        st.session_state["admin_flash"] = ("error", f"参加名簿の保存に失敗しました: {e}")
                    st.rerun()

        st.subheader("⚙️ マクロ環境コントロール (需要・生産効率・ブランド維持・R&D・資本コスト・借入上限)")
        col_d1, col_d2, col_d3 = st.columns(3)
        with col_d1:
            gen_demand = st.number_input("汎用 総需要 [個]", min_value=0, value=max(0, safe_int(m_param(market, 'gen_total_demand'))), step=1000)
            gen_factor = st.slider("汎用 生産効率", 0.5, 1.5, clamp(safe_float(m_param(market, 'gen_bottleneck_factor'), 1.0), 0.5, 1.5), 0.1)
            gen_carry_input = st.slider("汎用 前期シェア維持率 (%)", 0, 50, clamp(gen_carry_pct, 0, 50), 5)
            gen_fail_input = st.slider("汎用 R&D失敗確率 (%)", 0, 80, clamp(gen_fail_pct, 0, 80), 5)
            gen_great_input = st.slider("汎用 R&D大成功(3倍)確率 (%)", 0, 50, clamp(gen_great_pct, 0, 50), 5)
        with col_d2:
            mid_demand = st.number_input("中間 総需要 [個]", min_value=0, value=max(0, safe_int(m_param(market, 'mid_total_demand'))), step=1000)
            mid_factor = st.slider("中間 生産効率", 0.5, 1.5, clamp(safe_float(m_param(market, 'mid_bottleneck_factor'), 1.0), 0.5, 1.5), 0.1)
            mid_carry_input = st.slider("中間 前期シェア維持率 (%)", 0, 50, clamp(mid_carry_pct, 0, 50), 5)
            mid_fail_input = st.slider("中間 R&D失敗確率 (%)", 0, 80, clamp(mid_fail_pct, 0, 80), 5)
            mid_great_input = st.slider("中間 R&D大成功(3倍)確率 (%)", 0, 50, clamp(mid_great_pct, 0, 50), 5)
        with col_d3:
            adv_demand = st.number_input("先端 総需要 [個]", min_value=0, value=max(0, safe_int(m_param(market, 'adv_total_demand'))), step=1000)
            adv_factor = st.slider("先端 生産効率", 0.5, 1.5, clamp(safe_float(m_param(market, 'adv_bottleneck_factor'), 1.0), 0.5, 1.5), 0.1)
            adv_carry_input = st.slider("先端 前期シェア維持率 (%)", 0, 50, clamp(adv_carry_pct, 0, 50), 5)
            adv_fail_input = st.slider("先端 R&D失敗確率 (%)", 0, 80, clamp(adv_fail_pct, 0, 80), 5)
            adv_great_input = st.slider("先端 R&D大成功(3倍)確率 (%)", 0, 50, clamp(adv_great_pct, 0, 50), 5)

        col_f1, col_f2 = st.columns(2)
        with col_f1:
            coe_input = st.slider("企業価値算定の資本コスト（株主期待収益率 %）", 5, 25, clamp(coe_pct, 5, 25), 1)
        with col_f2:
            max_debt_input = st.slider(
                "借入金の上限（融資枠） [千円]（100,000千円＝1億円）",
                min_value=0,
                max_value=3000000,
                value=clamp(max_debt_limit, 0, 3000000),
                step=100000
            )
            st.caption(f"設定中の借入上限：**{max_debt_input:,} 千円（{max_debt_input/100000:.1f} 億円）**")

        if st.button("市場環境を保存"):
            if gen_demand < 0 or mid_demand < 0 or adv_demand < 0:
                st.error("総需要には0以上の値を指定してください。")
            elif (gen_fail_input + gen_great_input > 100) or (mid_fail_input + mid_great_input > 100) or (adv_fail_input + adv_great_input > 100):
                st.error("各セグメントの「失敗確率＋大成功確率」が100%を超えないように設定してください。")
            else:
                try:
                    db.collection('market_state').document('current').update({
                        'gen_total_demand': int(gen_demand), 'gen_bottleneck_factor': float(gen_factor),
                        'gen_share_carryover_rate': round(gen_carry_input / 100.0, 2),
                        'gen_rd_fail_rate': round(gen_fail_input / 100.0, 2), 'gen_rd_great_rate': round(gen_great_input / 100.0, 2),
                        'mid_total_demand': int(mid_demand), 'mid_bottleneck_factor': float(mid_factor),
                        'mid_share_carryover_rate': round(mid_carry_input / 100.0, 2),
                        'mid_rd_fail_rate': round(mid_fail_input / 100.0, 2), 'mid_rd_great_rate': round(mid_great_input / 100.0, 2),
                        'adv_total_demand': int(adv_demand), 'adv_bottleneck_factor': float(adv_factor),
                        'adv_share_carryover_rate': round(adv_carry_input / 100.0, 2),
                        'adv_rd_fail_rate': round(adv_fail_input / 100.0, 2), 'adv_rd_great_rate': round(adv_great_input / 100.0, 2),
                        'cost_of_equity': round(coe_input / 100.0, 2),
                        'max_debt_limit': int(max_debt_input)
                    })
                    st.session_state["admin_flash"] = ("success", "市場環境（需要・生産効率・ブランド維持率・R&D確率・資本コスト・借入上限）を保存しました。")
                except Exception as e:
                    st.session_state["admin_flash"] = ("error", f"市場環境の保存に失敗しました: {e}")
                st.rerun()
        st.markdown("---")

        if not all_submitted:
            st.info("全参加チームの提出が完了すると、決算処理を実行できます。")
        elif not submission_locked:
            st.info("全参加チームが提出済みです。上の **「🔒 受付を締め切る」** を押してから決算処理を実行してください。")
        else:
            if st.button(f"🚀 第 {current_turn} 期の決算処理を実行する", type="primary", use_container_width=True):
                try:
                    ok, msg = tx_execute_settlement(
                        db.transaction(),
                        db.collection('market_state').document('current'),
                        current_session_id,
                        current_turn
                    )
                    st.session_state["admin_flash"] = ("success" if ok else "error", msg)
                except Exception as e:
                    st.session_state["admin_flash"] = ("error", f"決算処理中にエラーが発生しました: {e}")
                st.rerun()

        st.markdown("---")
        with st.expander("⚠️ ゲームデータの初期化（第1期へリセット）"):
            st.caption("全12チームの財務・在庫・設備・無形資産・履歴を第1期の初期状態（現預金・資本金 100,000 千円）へ戻します。PIN・参加名簿・市場環境設定は保持されます。")
            profile_mode = st.radio(
                "会社名・社員名の扱い",
                ["会社名・社員名も初期化する（別クラス用）", "会社名・社員名は残す（同クラスで再試合）"],
                horizontal=True,
                key="admin_reset_profile_mode"
            )
            reset_code = st.text_input("確認のため「RESET」と入力してください", key="admin_reset_code")
            if st.button(
                "🔄 ゲームデータを第1期へ初期化する",
                type="primary",
                disabled=(reset_code.strip() != "RESET")
            ):
                try:
                    keep_prof = (profile_mode == "会社名・社員名は残す（同クラスで再試合）")
                    reset_game_data(keep_profiles=keep_prof)
                    st.session_state["admin_flash"] = ("success", "✅ ゲームデータを第1期の初期状態へリセットしました。")
                except Exception as e:
                    st.session_state["admin_flash"] = ("error", f"初期化中にエラーが発生しました: {e}")
                st.rerun()

    with admin_tab_rules:
        render_rule_guide(market)
