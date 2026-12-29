"""Streamlit frontend for the Google ADK + MongoDB AI Database Chatbot."""

from __future__ import annotations

import base64
import html
from pathlib import Path
import threading
import uuid
from typing import Any

import pandas as pd
import streamlit as st

from agent.agent import create_store_agent
from agent.runner import ADKChatRunner
from config import Settings, load_settings
from db.client import MongoDatabaseManager
from db.repository import DatabaseOperationError, StoreRepository
from db.seed import seed_database


class RuntimePolicy:
    """Thread-safe policy flag shared between Streamlit UI and ADK background loop."""

    def __init__(self, read_only: bool = False) -> None:
        self._lock = threading.Lock()
        self._read_only = read_only

    def is_read_only(self) -> bool:
        with self._lock:
            return self._read_only

    def set_read_only(self, value: bool) -> None:
        with self._lock:
            self._read_only = bool(value)


# ---------------------------------------------------------------------------
# Crisp inline SVG assets matching the soft lavender-blue-violet theme
# ---------------------------------------------------------------------------
SIDEBAR_DB_ICON_SVG = """
<svg width="46" height="46" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="sDbSide" x1="10" y1="20" x2="54" y2="54" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#3B82F6"/>
      <stop offset="55%" stop-color="#4F46E5"/>
      <stop offset="100%" stop-color="#7C3AED"/>
    </linearGradient>
    <linearGradient id="sDbTop" x1="14" y1="8" x2="50" y2="26" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#93C5FD"/>
      <stop offset="100%" stop-color="#6366F1"/>
    </linearGradient>
    <filter id="sShadow" x="2" y="4" width="60" height="60" filterUnits="userSpaceOnUse">
      <feDropShadow dx="0" dy="5" stdDeviation="4" flood-color="#4F46E5" flood-opacity="0.28"/>
    </filter>
  </defs>
  <g filter="url(#sShadow)">
    <path d="M12 18C12 12.5 21 9 32 9C43 9 52 12.5 52 18V45C52 50.5 43 54 32 54C21 54 12 50.5 12 45V18Z" fill="url(#sDbSide)"/>
    <ellipse cx="32" cy="18" rx="20" ry="8.5" fill="url(#sDbTop)"/>
    <path d="M12 27.5C12 32.5 21 36 32 36C43 36 52 32.5 52 27.5" stroke="rgba(255,255,255,0.48)" stroke-width="2.5" stroke-linecap="round"/>
    <path d="M12 37C12 42 21 45.5 32 45.5C43 45.5 52 42 52 37" stroke="rgba(255,255,255,0.42)" stroke-width="2.5" stroke-linecap="round"/>
    <ellipse cx="26" cy="15.5" rx="8" ry="2.6" fill="rgba(255,255,255,0.35)"/>
  </g>
</svg>
"""

MONGO_LEAF_SVG = """
<svg width="18" height="18" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M12.2 2C12.2 2 6.4 7.7 6.4 13.6C6.4 17.6 9 20.5 11.4 21.6V23H13V21.6C15.4 20.5 18 17.6 18 13.6C18 7.7 12.2 2 12.2 2Z" fill="#16A34A"/>
  <path d="M12.2 4.4V21.2C14.7 20 16.9 17.3 16.9 13.6C16.9 9 13.2 5.4 12.2 4.4Z" fill="#22C55E"/>
  <path d="M12.2 7.5V21" stroke="#DCFCE7" stroke-width="1" stroke-linecap="round"/>
</svg>
"""

GEMINI_SPARK_SVG = """
<svg width="18" height="18" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="gemG" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#F59E0B"/>
      <stop offset="55%" stop-color="#FB7185"/>
      <stop offset="100%" stop-color="#6366F1"/>
    </linearGradient>
  </defs>
  <path d="M12 2C12.6 7.4 16.6 11.4 22 12C16.6 12.6 12.6 16.6 12 22C11.4 16.6 7.4 12.6 2 12C7.4 11.4 11.4 7.4 12 2Z" fill="url(#gemG)"/>
</svg>
"""

HERO_ROBOT_SVG = """
<svg width="136" height="132" viewBox="0 0 160 155" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="botBody" x1="40" y1="20" x2="120" y2="140" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="70%" stop-color="#E0EAFF"/>
      <stop offset="100%" stop-color="#BFDBFE"/>
    </linearGradient>
    <linearGradient id="botBlue" x1="20" y1="40" x2="140" y2="120" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#60A5FA"/>
      <stop offset="100%" stop-color="#2563EB"/>
    </linearGradient>
    <linearGradient id="botScreen" x1="48" y1="36" x2="112" y2="82" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0B1224"/>
      <stop offset="100%" stop-color="#1E293B"/>
    </linearGradient>
    <linearGradient id="lapLid" x1="50" y1="88" x2="122" y2="132" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#60A5FA"/>
      <stop offset="100%" stop-color="#3B82F6"/>
    </linearGradient>
  </defs>
  <!-- Motion sparkles -->
  <path d="M126 24L132 16M134 34L144 30M128 45L137 46" stroke="rgba(255,255,255,0.85)" stroke-width="3.2" stroke-linecap="round"/>
  <!-- Soft ground shadow -->
  <ellipse cx="80" cy="142" rx="44" ry="8" fill="rgba(15,23,42,0.22)"/>
  <!-- Antenna -->
  <line x1="80" y1="24" x2="80" y2="13" stroke="#E0EAFF" stroke-width="4" stroke-linecap="round"/>
  <circle cx="80" cy="11" r="6" fill="#67E8F9"/>
  <!-- Headband & headphones -->
  <path d="M40 54C40 28 120 28 120 54" stroke="#3B82F6" stroke-width="7" stroke-linecap="round"/>
  <rect x="26" y="46" width="16" height="30" rx="8" fill="url(#botBlue)"/>
  <rect x="30" y="51" width="5" height="20" rx="2.5" fill="rgba(255,255,255,0.45)"/>
  <rect x="118" y="46" width="16" height="30" rx="8" fill="url(#botBlue)"/>
  <rect x="125" y="51" width="5" height="20" rx="2.5" fill="rgba(255,255,255,0.45)"/>
  <!-- Head -->
  <rect x="40" y="27" width="80" height="60" rx="24" fill="url(#botBody)" stroke="rgba(255,255,255,0.85)" stroke-width="2"/>
  <!-- Visor -->
  <rect x="49" y="37" width="62" height="38" rx="14" fill="url(#botScreen)"/>
  <!-- Glowing eyes -->
  <rect x="61" y="49" width="11" height="12" rx="5.5" fill="#67E8F9"/>
  <rect x="88" y="49" width="11" height="12" rx="5.5" fill="#67E8F9"/>
  <circle cx="64.5" cy="52" r="2" fill="#FFFFFF"/>
  <circle cx="91.5" cy="52" r="2" fill="#FFFFFF"/>
  <!-- Smile -->
  <path d="M72 65C75.5 69 84.5 69 88 65" stroke="#67E8F9" stroke-width="2.6" stroke-linecap="round"/>
  <!-- Torso -->
  <rect x="52" y="90" width="56" height="40" rx="18" fill="url(#botBody)"/>
  <!-- Left & right arms -->
  <ellipse cx="44" cy="108" rx="10" ry="16" transform="rotate(-18 44 108)" fill="#DBEAFE"/>
  <ellipse cx="116" cy="108" rx="10" ry="16" transform="rotate(18 116 108)" fill="#DBEAFE"/>
  <!-- Feet -->
  <ellipse cx="64" cy="133" rx="12" ry="7" fill="#3B82F6"/>
  <ellipse cx="96" cy="133" rx="12" ry="7" fill="#3B82F6"/>
  <!-- Laptop -->
  <path d="M62 96L122 92L116 128L56 132L62 96Z" fill="url(#lapLid)" stroke="rgba(255,255,255,0.65)" stroke-width="1.8"/>
  <!-- Tiny Google-inspired colorful ring icon on laptop -->
  <circle cx="89" cy="112" r="9.5" fill="#FFFFFF"/>
  <path d="M89 105.5A6.5 6.5 0 0 1 94.8 109L91.8 110.8A3 3 0 0 0 89 109Z" fill="#EA4335"/>
  <path d="M95.5 112A6.5 6.5 0 0 1 90 118.4L89.6 115A3 3 0 0 0 92 112Z" fill="#4285F4"/>
  <path d="M89 118.5A6.5 6.5 0 0 1 83.2 115L86.2 113.2A3 3 0 0 0 89 115Z" fill="#34A853"/>
  <path d="M82.5 112A6.5 6.5 0 0 1 89 105.5V109A3 3 0 0 0 86 112Z" fill="#FBBC05"/>
  <rect x="89" y="110.8" width="6.2" height="2.6" rx="1" fill="#4285F4"/>
</svg>
"""

HERO_DB_LEAF_SVG = """
<svg width="118" height="122" viewBox="0 0 130 135" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="hDb" x1="20" y1="26" x2="100" y2="112" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="rgba(224,231,255,0.92)"/>
      <stop offset="50%" stop-color="rgba(165,180,252,0.78)"/>
      <stop offset="100%" stop-color="rgba(99,102,241,0.72)"/>
    </linearGradient>
    <linearGradient id="hLeaf" x1="78" y1="54" x2="116" y2="112" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#4ADE80"/>
      <stop offset="65%" stop-color="#16A34A"/>
      <stop offset="100%" stop-color="#15803D"/>
    </linearGradient>
  </defs>
  <!-- Sparkles -->
  <path d="M104 20L106 27L113 29L106 31L104 38L102 31L95 29L102 27L104 20Z" fill="rgba(255,255,255,0.65)"/>
  <circle cx="24" cy="40" r="3" fill="rgba(255,255,255,0.45)"/>
  <!-- Soft base shadow -->
  <ellipse cx="62" cy="116" rx="40" ry="8" fill="rgba(15,23,42,0.20)"/>
  <!-- Stacked glass DB cylinder -->
  <path d="M22 36C22 26 40 19 62 19C84 19 102 26 102 36V96C102 106 84 113 62 113C40 113 22 106 22 96V36Z" fill="url(#hDb)" stroke="rgba(255,255,255,0.6)" stroke-width="2"/>
  <ellipse cx="62" cy="36" rx="40" ry="15" fill="rgba(238,242,255,0.85)" stroke="rgba(255,255,255,0.8)" stroke-width="1.5"/>
  <path d="M22 57C22 66 40 73 62 73C84 73 102 66 102 57" stroke="rgba(255,255,255,0.65)" stroke-width="2.5"/>
  <path d="M22 77C22 86 40 93 62 93C84 93 102 86 102 77" stroke="rgba(255,255,255,0.6)" stroke-width="2.5"/>
  <!-- Vibrant MongoDB-inspired leaf -->
  <path d="M98 54C98 54 78 72 78 90C78 103 87 112 96 115C105 112 115 103 115 89C115 71 98 54 98 54Z" fill="url(#hLeaf)" stroke="rgba(255,255,255,0.45)" stroke-width="1.5"/>
  <path d="M97 65V119" stroke="#DCFCE7" stroke-width="2.2" stroke-linecap="round"/>
</svg>
"""

CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
}

/* Soft lavender-ice app background */
.stApp {
    background: linear-gradient(180deg, #F4F6FF 0%, #F1F4FC 100%);
}

/* Keep Streamlit top toolbar clean & subtle without clipping hero */
header[data-testid="stHeader"] {
    background: rgba(244, 246, 255, 0.85);
    backdrop-filter: blur(8px);
}

.block-container {
    padding-top: 3.4rem !important;
    padding-bottom: 2.5rem !important;
    padding-left: 1.75rem !important;
    padding-right: 1.75rem !important;
    max-width: 1320px;
}

/* Top-right status row above banner */
.status-bar-row {
    display: flex;
    justify-content: flex-end;
    align-items: center;
    margin-bottom: 0.65rem;
}
.live-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.34rem 0.9rem;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 600;
    box-shadow: 0 3px 10px -4px rgba(15, 23, 42, 0.14);
}
.live-pill-ok {
    background: #DCFCE7;
    color: #166534;
    border: 1px solid #86EFAC;
}
.live-pill-warn {
    background: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
}
.live-pill-err {
    background: #FEE2E2;
    color: #991B1B;
    border: 1px solid #FCA5A5;
}
.status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
}
.dot-ok { background: #16A34A; box-shadow: 0 0 6px #22C55E; }
.dot-warn { background: #D97706; box-shadow: 0 0 6px #F59E0B; }
.dot-err { background: #DC2626; box-shadow: 0 0 6px #EF4444; }

/* Vibrant Wave Hero Banner */
.hero-banner {
    position: relative;
    overflow: hidden;
    border-radius: 22px;
    background: linear-gradient(118deg, #1B66F0 0%, #3F5BE8 50%, #7C5CFA 100%);
    padding: 1.3rem 1.75rem;
    margin-bottom: 1.1rem;
    box-shadow: 0 18px 38px -18px rgba(63, 91, 232, 0.52);
    border: 1px solid rgba(255, 255, 255, 0.25);
}
.hero-wave-bg {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    z-index: 0;
}
.hero-inner {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1.25rem;
}
.hero-art-left {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
}
.hero-content {
    flex: 1 1 auto;
    min-width: 0;
}
.hero-art-right {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
}
@media (max-width: 960px) {
    .hero-art-left, .hero-art-right { display: none; }
}
.hero-title {
    font-size: 2.05rem;
    font-weight: 800;
    letter-spacing: -0.025em;
    color: #FFFFFF;
    margin: 0;
    line-height: 1.15;
    text-shadow: 0 2px 10px rgba(15, 23, 42, 0.14);
}
.hero-subtitle {
    font-size: 0.96rem;
    color: rgba(248, 250, 252, 0.92);
    margin: 0.45rem 0 0 0;
    line-height: 1.48;
    max-width: 640px;
}
.hero-badges {
    display: flex;
    flex-wrap: wrap;
    gap: 0.45rem;
    margin-top: 0.9rem;
}
.hero-chip {
    display: inline-flex;
    align-items: center;
    padding: 0.27rem 0.78rem;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 600;
    background: rgba(255, 255, 255, 0.16);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.28);
    backdrop-filter: blur(8px);
}

/* Sidebar Styling (soft lavender panel + subtle bottom waves) */
section[data-testid="stSidebar"] {
    background:
        radial-gradient(circle at 0% 100%, rgba(167, 139, 250, 0.22), transparent 45%),
        radial-gradient(circle at 100% 100%, rgba(129, 140, 248, 0.22), transparent 50%),
        linear-gradient(180deg, #F6F8FF 0%, #EEF1FD 100%);
    border-right: 1px solid #DDE3FA;
}
section[data-testid="stSidebar"] > div:first-child {
    padding-top: 1.1rem;
}
.sidebar-brand-card {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0.85rem 0.9rem;
    border-radius: 16px;
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid #E0E7FF;
    box-shadow: 0 6px 18px -12px rgba(63, 91, 232, 0.28);
    margin-bottom: 1rem;
}
.sidebar-brand-title {
    font-size: 1.03rem;
    font-weight: 700;
    color: #0F172A;
    margin: 0;
    line-height: 1.2;
}
.sidebar-brand-sub {
    font-size: 0.78rem;
    color: #64748B;
    margin: 0.15rem 0 0 0;
    line-height: 1.25;
}
.sb-section-title {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    font-size: 0.88rem;
    font-weight: 700;
    color: #0F172A;
    margin: 0.85rem 0 0.5rem 0;
}
.health-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 0.52rem 0.72rem;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid #E2E8F8;
    margin-bottom: 0.45rem;
    box-shadow: 0 2px 8px -6px rgba(15, 23, 42, 0.12);
}
.health-left {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.84rem;
    font-weight: 600;
    color: #1E293B;
}
.pill-ok {
    background: #DCFCE7;
    color: #15803D;
    border: 1px solid #BBF7D0;
    font-weight: 600;
    font-size: 0.72rem;
    padding: 0.16rem 0.62rem;
    border-radius: 999px;
}
.pill-err {
    background: #FEE2E2;
    color: #B91C1C;
    border: 1px solid #FECACA;
    font-weight: 600;
    font-size: 0.72rem;
    padding: 0.16rem 0.62rem;
    border-radius: 999px;
}
.pill-warn {
    background: #FEF3C7;
    color: #92400E;
    border: 1px solid #FDE68A;
    font-weight: 600;
    font-size: 0.72rem;
    padding: 0.16rem 0.62rem;
    border-radius: 999px;
}
section[data-testid="stSidebar"] hr {
    margin: 0.8rem 0 !important;
    border-color: #DDE3FA !important;
}

/* Soft rose styling for the Clear Chat button */
.clear-btn-wrap .stButton > button {
    background: #FFF5F6 !important;
    border: 1px solid #F8B4BC !important;
    color: #9F1239 !important;
    font-weight: 600 !important;
}
.clear-btn-wrap .stButton > button:hover {
    background: #FFE4E8 !important;
    border-color: #F43F5E !important;
    color: #881337 !important;
}

/* General crisp buttons */
.stButton > button {
    border-radius: 12px !important;
    font-weight: 600 !important;
    font-size: 0.84rem !important;
    background: #FFFFFF !important;
    border: 1px solid #CBD5F0 !important;
    color: #1E293B !important;
    box-shadow: 0 2px 6px -4px rgba(37, 99, 235, 0.15) !important;
    transition: all 0.15s ease !important;
}
.stButton > button:hover {
    border-color: #3B82F6 !important;
    color: #1D4ED8 !important;
    background: #EFF6FF !important;
}

/* Tabs */
button[data-baseweb="tab"] {
    font-weight: 600 !important;
    font-size: 0.92rem !important;
    padding: 0.6rem 1.05rem !important;
    color: #475569 !important;
}
button[data-baseweb="tab"][aria-selected="true"] {
    color: #1D4ED8 !important;
}

/* Chat message cards */
div[data-testid="stChatMessage"] {
    background: rgba(255, 255, 255, 0.96);
    border: 1px solid #DDE3FA;
    border-radius: 16px;
    padding: 0.9rem 1.15rem;
    margin-bottom: 0.7rem;
    box-shadow: 0 6px 18px -14px rgba(30, 58, 138, 0.28);
}

/* KPI Grid */
.kpi-grid {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 0.85rem;
    margin-bottom: 1.15rem;
}
@media (max-width: 900px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.kpi-card {
    background: #FFFFFF;
    border: 1px solid #DDE3FA;
    border-radius: 16px;
    padding: 1rem 1.15rem;
    box-shadow: 0 6px 18px -14px rgba(63, 91, 232, 0.28);
    transition: transform 0.15s ease, box-shadow 0.15s ease;
}
.kpi-card:hover {
    transform: translateY(-2px);
    box-shadow: 0 12px 24px -14px rgba(63, 91, 232, 0.35);
}
.kpi-label {
    font-size: 0.75rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #64748B;
    margin-bottom: 0.35rem;
}
.kpi-value {
    font-size: 1.65rem;
    font-weight: 800;
    color: #0F172A;
    line-height: 1.15;
}
.kpi-accent { font-size: 0.75rem; color: #2563EB; margin-top: 0.28rem; font-weight: 600; }
.kpi-warn .kpi-accent { color: #D97706; }
.kpi-green .kpi-accent { color: #059669; }

/* Starter cards */
.section-card {
    background: #FFFFFF;
    border: 1px solid #DDE3FA;
    border-radius: 15px;
    padding: 0.95rem 1.05rem;
    margin-bottom: 0.45rem;
    box-shadow: 0 6px 16px -14px rgba(63, 91, 232, 0.28);
}
.section-card-title {
    font-size: 0.88rem;
    font-weight: 700;
    color: #0F172A;
    margin: 0 0 0.3rem 0;
}
.starter-hint {
    font-size: 0.78rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.045em;
    color: #64748B;
    margin: 0.55rem 0 0.45rem 0;
}

/* Audit badge */
.audit-badge {
    display: inline-block;
    padding: 0.18rem 0.62rem;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
}
.audit-insert { background: #DCFCE7; color: #166534; }
.audit-update { background: #DBEAFE; color: #1E40AF; }
.audit-status { background: #FEF3C7; color: #92400E; }

.app-footer {
    text-align: center;
    font-size: 0.78rem;
    color: #64748B;
    margin-top: 1.8rem;
    padding-top: 0.75rem;
    border-top: 1px solid #DDE3FA;
}
</style>
"""


@st.cache_resource
def get_app_services() -> dict[str, Any]:
    """Initialize singleton MongoDB client, repository, policy, and ADK runner."""
    settings: Settings = load_settings()
    policy = RuntimePolicy(read_only=settings.read_only_mode)
    db_manager = MongoDatabaseManager(
        uri=settings.mongodb_uri,
        db_name=settings.mongodb_db_name,
        timeout_ms=settings.mongodb_timeout_ms,
    )
    repository = StoreRepository(
        db_manager=db_manager,
        read_only_provider=policy.is_read_only,
    )
    runner = None
    if settings.has_api_key:
        agent = create_store_agent(repository=repository, model=settings.gemini_model)
        runner = ADKChatRunner(agent=agent, app_name=settings.adk_app_name)

    return {
        "settings": settings,
        "policy": policy,
        "db_manager": db_manager,
        "repository": repository,
        "runner": runner,
    }


def _ensure_session_state() -> None:
    if "user_id" not in st.session_state:
        st.session_state.user_id = f"user-{uuid.uuid4().hex[:8]}"
    if "session_id" not in st.session_state:
        st.session_state.session_id = f"session-{uuid.uuid4().hex[:10]}"
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {
                "role": "assistant",
                "content": (
                    "Welcome! I'm **StoreDB Assistant**, your AI database copilot powered by "
                    "**Google ADK**, **Gemini**, and **MongoDB**.\n\n"
                    "Ask me anything in plain English — I can **search & retrieve** records, "
                    "**insert** new products/customers/orders, and **safely update** existing data "
                    "with full validation and audit tracking."
                ),
                "tool_calls": [],
                "tool_responses": [],
                "elapsed_ms": None,
            }
        ]
    if "pending_prompt" not in st.session_state:
        st.session_state.pending_prompt = None


def _render_tool_trace(
    tool_calls: list[dict[str, Any]],
    tool_responses: list[dict[str, Any]],
    elapsed_ms: float | None,
) -> None:
    if not tool_calls and not tool_responses:
        return
    timing = f" · {elapsed_ms:.0f} ms" if elapsed_ms is not None else ""
    label = f"🔧 Tool Execution Trace ({len(tool_calls)} call{'s' if len(tool_calls) != 1 else ''}{timing})"
    with st.expander(label, expanded=False):
        for idx, call in enumerate(tool_calls):
            st.markdown(f"**{idx + 1}. Called `{call['name']}`**")
            st.json(call.get("args", {}), expanded=False)
            if idx < len(tool_responses):
                resp = tool_responses[idx].get("response", {})
                ok = isinstance(resp, dict) and resp.get("ok")
                badge = "✅ Success" if ok else "⚠️ Validation / Policy Error"
                st.caption(f"MongoDB response from `{tool_responses[idx]['name']}` — {badge}")
                st.json(resp, expanded=False)


def _format_products_df(records: list[dict[str, Any]]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(
        [
            {
                "SKU": r.get("sku"),
                "Name": r.get("name"),
                "Category": r.get("category"),
                "Price ($)": f"{float(r.get('price', 0)):,.2f}",
                "Stock": r.get("stock"),
                "Status": str(r.get("status", "")).replace("_", " ").title(),
                "Tags": ", ".join(r.get("tags", [])) if isinstance(r.get("tags"), list) else str(r.get("tags", "")),
                "Ver": r.get("version", 1),
                "Updated": str(r.get("updated_at", ""))[:19].replace("T", " "),
            }
            for r in records
        ]
    )


def _format_customers_df(records: list[dict[str, Any]]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(
        [
            {
                "Customer ID": r.get("customer_id"),
                "Name": r.get("name"),
                "Email": r.get("email"),
                "Phone": r.get("phone", ""),
                "City": r.get("city"),
                "Tier": str(r.get("tier", "")).title(),
                "Ver": r.get("version", 1),
                "Updated": str(r.get("updated_at", ""))[:19].replace("T", " "),
            }
            for r in records
        ]
    )


def _format_orders_df(records: list[dict[str, Any]]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame()
    return pd.DataFrame(
        [
            {
                "Order ID": r.get("order_id"),
                "Customer": r.get("customer_id"),
                "Items": ", ".join(f"{it.get('quantity', 1)}× {it.get('sku', '?')}" for it in r.get("items", [])),
                "Total ($)": f"{float(r.get('total_amount', 0)):,.2f}",
                "Status": str(r.get("status", "")).title(),
                "Shipping Address": r.get("shipping_address"),
                "Notes": r.get("notes", ""),
                "Ver": r.get("version", 1),
                "Updated": str(r.get("updated_at", ""))[:19].replace("T", " "),
            }
            for r in records
        ]
    )


def _handle_user_prompt(
    prompt: str,
    runner: ADKChatRunner | None,
    mongo_connected: bool,
    settings: Settings,
) -> None:
    st.session_state.messages.append(
        {"role": "user", "content": prompt, "tool_calls": [], "tool_responses": [], "elapsed_ms": None}
    )

    if not settings.has_api_key or runner is None:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": (
                    "⚠️ **Gemini API key is not configured.** Copy `.env.example` to `.env`, "
                    "set a valid `GOOGLE_API_KEY`, and restart the Streamlit app."
                ),
                "tool_calls": [],
                "tool_responses": [],
                "elapsed_ms": None,
            }
        )
        return

    if not mongo_connected:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": (
                    "⚠️ **MongoDB is currently unreachable.** Make sure MongoDB is running "
                    f"at `{settings.safe_mongodb_uri}` and click **Refresh** in the sidebar."
                ),
                "tool_calls": [],
                "tool_responses": [],
                "elapsed_ms": None,
            }
        )
        return

    with st.chat_message("user", avatar="🙂"):
        st.markdown(prompt)

    with st.chat_message("assistant", avatar="🤖"):
        with st.spinner("Processing via Google ADK & querying MongoDB..."):
            result = runner.send_message(
                user_id=st.session_state.user_id,
                session_id=st.session_state.session_id,
                message=prompt,
            )

        if result.error:
            st.error(result.error)
            assistant_text = f"⚠️ {result.error}"
        else:
            assistant_text = result.response_text
            st.markdown(assistant_text)

        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": assistant_text,
                "tool_calls": result.tool_calls,
                "tool_responses": result.tool_responses,
                "elapsed_ms": result.elapsed_ms,
            }
        )


def _load_sidebar_icon_html() -> str:
    icon_path = Path(__file__).parent / "assets" / "db_icon.png"
    if icon_path.exists():
        encoded = base64.b64encode(icon_path.read_bytes()).decode("ascii")
        return (
            f'<img src="data:image/png;base64,{encoded}" alt="StoreDB" '
            'style="width:46px;height:46px;border-radius:12px;object-fit:cover;'
            'box-shadow:0 4px 12px -4px rgba(79,70,229,0.38);" />'
        )
    return SIDEBAR_DB_ICON_SVG


def main() -> None:
    st.set_page_config(
        page_title="StoreDB Assistant · Google ADK & MongoDB",
        page_icon="🤖",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

    _ensure_session_state()
    services = get_app_services()
    settings: Settings = services["settings"]
    policy: RuntimePolicy = services["policy"]
    db_manager: MongoDatabaseManager = services["db_manager"]
    repository: StoreRepository = services["repository"]
    runner: ADKChatRunner | None = services["runner"]

    health = db_manager.ping()
    mongo_connected: bool = health["connected"]

    # ------------------------------------------------------------------
    # Sidebar: Glossy Brand Card, Clean Health Pills, Controls & Actions
    # ------------------------------------------------------------------
    with st.sidebar:
        st.markdown(
            f"""
            <div class="sidebar-brand-card">
                <div style="flex:0 0 auto;">{_load_sidebar_icon_html()}</div>
                <div>
                    <p class="sidebar-brand-title">StoreDB Assistant</p>
                    <p class="sidebar-brand-sub">Natural-language MongoDB Agent</p>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        health_dot = "dot-ok" if (mongo_connected and settings.has_api_key) else "dot-err"
        db_pill = (
            '<span class="pill-ok">Connected</span>'
            if mongo_connected
            else '<span class="pill-err">Offline</span>'
        )
        ai_pill = (
            '<span class="pill-ok">Ready</span>'
            if settings.has_api_key
            else '<span class="pill-warn">No Key</span>'
        )
        st.markdown(
            f"""
            <div class="sb-section-title">
                <span class="status-dot {health_dot}"></span> System Health
            </div>
            <div class="health-row">
                <span class="health-left">{MONGO_LEAF_SVG} MongoDB</span>
                {db_pill}
            </div>
            <div class="health-row">
                <span class="health-left">{GEMINI_SPARK_SVG} Gemini API</span>
                {ai_pill}
            </div>
            """,
            unsafe_allow_html=True,
        )
        if not mongo_connected and health.get("error"):
            st.error(health["error"])

        st.divider()
        st.markdown('<div class="sb-section-title">Safety &amp; Trace Controls</div>', unsafe_allow_html=True)
        read_only = st.toggle(
            "🔒 Read-Only Mode",
            value=policy.is_read_only(),
            help="Blocks all insert/update operations at the repository layer.",
        )
        policy.set_read_only(read_only)
        if read_only:
            st.info("Writes are blocked — view/search only.")

        show_trace = st.toggle(
            "🔧 Show Tool Trace",
            value=True,
            help="Show Google ADK tool calls and live MongoDB responses under each reply.",
        )

        st.divider()
        st.markdown('<div class="sb-section-title">Quick Actions</div>', unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        with c1:
            if st.button("🌱 Seed DB", width="stretch", disabled=not mongo_connected):
                try:
                    inserted = seed_database(db_manager)
                    st.toast(
                        f"Seeded — products: {inserted['products']}, "
                        f"customers: {inserted['customers']}, orders: {inserted['orders']}",
                        icon="✅",
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Seed failed: {exc}")
        with c2:
            if st.button("↻ Refresh", width="stretch"):
                st.rerun()

        st.markdown('<div class="clear-btn-wrap">', unsafe_allow_html=True)
        if st.button("🧹 Clear Chat Session", width="stretch"):
            if runner is not None:
                runner.reset_session(st.session_state.user_id, st.session_state.session_id)
            st.session_state.messages = [st.session_state.messages[0]]
            st.session_state.session_id = f"session-{uuid.uuid4().hex[:10]}"
            st.toast("Chat cleared (MongoDB records untouched).", icon="🧹")
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)

        with st.expander("💡 Quick Sample Prompts", expanded=False):
            sample_prompts = [
                ("Overview", "Show me a summary of the database."),
                ("Low Stock", "List all low-stock products with 10 or fewer units."),
                ("Order History", "Show Priya Nair's full order history and lifetime spend."),
                (
                    "Insert Product",
                    "Add a new product: SKU ACC-305, name 'Mechanical Keycap Set', category Accessories, price 29.99, stock 20, tags 'keyboard,custom'.",
                ),
                ("Update Stock", "Update product ELEC-102 stock to 25 and price to 84.99."),
                ("Update Order", "Update order ORD-5003 status to processing."),
                ("Safety Test", "Try setting delivered order ORD-5001 back to pending."),
            ]
            for idx, (label, prompt_text) in enumerate(sample_prompts):
                if st.button(f"{label} →", key=f"sb_sample_{idx}", width="stretch", help=prompt_text):
                    st.session_state.pending_prompt = prompt_text

    # ------------------------------------------------------------------
    # Top Status Pill + Vibrant Wave Hero Banner
    # ------------------------------------------------------------------
    if mongo_connected and settings.has_api_key:
        if read_only:
            pill_html = '<span class="live-pill live-pill-warn"><span class="status-dot dot-warn"></span>Read-Only Mode Active</span>'
        else:
            pill_html = '<span class="live-pill live-pill-ok"><span class="status-dot dot-ok"></span>Live · MongoDB &amp; ADK Ready</span>'
    else:
        pill_html = '<span class="live-pill live-pill-err"><span class="status-dot dot-err"></span>Setup Required</span>'

    st.markdown(f'<div class="status-bar-row">{pill_html}</div>', unsafe_allow_html=True)

    st.markdown(
        f"""
        <div class="hero-banner">
            <svg class="hero-wave-bg" viewBox="0 0 1200 220" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
                <path d="M0 165 C220 90, 420 225, 720 135 C920 75, 1080 125, 1200 85 L1200 220 L0 220 Z" fill="rgba(255,255,255,0.08)"/>
                <path d="M0 120 C280 205, 520 55, 860 155 C1010 198, 1120 130, 1200 140 L1200 220 L0 220 Z" fill="rgba(255,255,255,0.06)"/>
                <circle cx="960" cy="40" r="2.2" fill="rgba(255,255,255,0.55)"/>
                <circle cx="420" cy="36" r="1.8" fill="rgba(255,255,255,0.45)"/>
                <circle cx="770" cy="182" r="2" fill="rgba(255,255,255,0.4)"/>
            </svg>
            <div class="hero-inner">
                <div class="hero-art-left">{HERO_ROBOT_SVG}</div>
                <div class="hero-content">
                    <h1 class="hero-title">StoreDB AI Database Assistant</h1>
                    <p class="hero-subtitle">
                        Query, insert, and safely update live MongoDB records using natural language —
                        powered by Google Agent Development Kit (ADK), Gemini, and Pydantic-validated tools.
                    </p>
                    <div class="hero-badges">
                        <span class="hero-chip">Google ADK · LlmAgent</span>
                        <span class="hero-chip">Gemini · {html.escape(settings.gemini_model)}</span>
                        <span class="hero-chip">MongoDB · {html.escape(settings.mongodb_db_name)}</span>
                        <span class="hero-chip">15 Validated Tools</span>
                        <span class="hero-chip">Optimistic Locking &amp; Audit Trail</span>
                    </div>
                </div>
                <div class="hero-art-right">{HERO_DB_LEAF_SVG}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ------------------------------------------------------------------
    # Main Navigation Tabs
    # ------------------------------------------------------------------
    tab_chat, tab_explorer, tab_audit = st.tabs(
        ["💬 AI Database Chat", "📊 Live Database Explorer", "📜 Audit Trail"]
    )

    # ------------------------------------------------------------------
    # TAB 1: Conversational Chat
    # ------------------------------------------------------------------
    with tab_chat:
        chat_container = st.container()
        with chat_container:
            for msg in st.session_state.messages:
                avatar = "🙂" if msg["role"] == "user" else "🤖"
                with st.chat_message(msg["role"], avatar=avatar):
                    st.markdown(msg["content"])
                    if show_trace and msg["role"] == "assistant":
                        _render_tool_trace(
                            msg.get("tool_calls", []),
                            msg.get("tool_responses", []),
                            msg.get("elapsed_ms"),
                        )

            if len(st.session_state.messages) == 1:
                st.markdown('<div class="starter-hint">Try one of these to get started</div>', unsafe_allow_html=True)
                starters = [
                    (
                        "📊 Database Summary",
                        "Live counts, categories, low-stock items & active revenue.",
                        "Show me a summary of the database.",
                    ),
                    (
                        "🔍 Search Low Stock",
                        "Find products with 10 or fewer units left in inventory.",
                        "List all low-stock products with 10 or fewer units.",
                    ),
                    (
                        "👤 Customer History",
                        "Cross-collection lookup of Priya Nair's orders & spend.",
                        "Show Priya Nair's full order history and lifetime spend.",
                    ),
                    (
                        "➕ Insert New Product",
                        "Add validated SKU ACC-305 directly into MongoDB.",
                        "Add a new product: SKU ACC-305, name 'Mechanical Keycap Set', category Accessories, price 29.99, stock 20, tags 'keyboard,custom'.",
                    ),
                ]
                s_cols = st.columns(4)
                for idx, (title, desc, prompt_text) in enumerate(starters):
                    with s_cols[idx]:
                        st.markdown(
                            f"""
                            <div class="section-card" style="min-height: 92px;">
                                <p class="section-card-title">{title}</p>
                                <p style="font-size: 0.8rem; color: #64748B; margin: 0; line-height: 1.4;">{desc}</p>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                        if st.button("Run prompt", key=f"starter_btn_{idx}", width="stretch"):
                            st.session_state.pending_prompt = prompt_text
                            st.rerun()

        typed_prompt = st.chat_input(
            "Ask StoreDB Assistant... (e.g., 'Find Electronics under $120' or 'Update ORD-5003 status to processing')"
        )
        active_prompt = typed_prompt or st.session_state.pending_prompt
        if st.session_state.pending_prompt:
            st.session_state.pending_prompt = None

        if active_prompt:
            with chat_container:
                _handle_user_prompt(active_prompt, runner, mongo_connected, settings)
            st.rerun()

    # ------------------------------------------------------------------
    # TAB 2: Live MongoDB Explorer & Visual Overview
    # ------------------------------------------------------------------
    with tab_explorer:
        if not mongo_connected:
            st.warning("Connect to MongoDB to explore live records and charts.")
        else:
            try:
                overview = repository.get_database_overview()
                counts = overview["counts"]
                st.markdown(
                    f"""
                    <div class="kpi-grid">
                        <div class="kpi-card">
                            <div class="kpi-label">Products</div>
                            <div class="kpi-value">{counts['products']}</div>
                            <div class="kpi-accent">{len(overview['categories'])} categories</div>
                        </div>
                        <div class="kpi-card">
                            <div class="kpi-label">Customers</div>
                            <div class="kpi-value">{counts['customers']}</div>
                            <div class="kpi-accent">Active directory</div>
                        </div>
                        <div class="kpi-card">
                            <div class="kpi-label">Orders</div>
                            <div class="kpi-value">{counts['orders']}</div>
                            <div class="kpi-accent">{overview['active_orders']} non-cancelled</div>
                        </div>
                        <div class="kpi-card kpi-warn">
                            <div class="kpi-label">Low Stock (≤10)</div>
                            <div class="kpi-value">{overview['low_stock_products']}</div>
                            <div class="kpi-accent">Needs attention</div>
                        </div>
                        <div class="kpi-card kpi-green">
                            <div class="kpi-label">Active Revenue</div>
                            <div class="kpi-value">${overview['non_cancelled_revenue']:,.2f}</div>
                            <div class="kpi-accent">{counts['audit_logs']} audit entries</div>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                products = repository.list_collection_records("products", limit=50)
                customers = repository.list_collection_records("customers", limit=50)
                orders = repository.list_collection_records("orders", limit=50)

                chart_l, chart_r = st.columns(2)
                with chart_l:
                    st.markdown("##### Orders by Status")
                    status_counts = overview.get("orders_by_status", {})
                    if status_counts:
                        status_df = pd.DataFrame(
                            [{"Status": k.title(), "Orders": v} for k, v in status_counts.items()]
                        ).set_index("Status")
                        st.bar_chart(status_df, color="#4357E8", height=220)
                    else:
                        st.caption("No orders yet.")
                with chart_r:
                    st.markdown("##### Inventory Stock by Category")
                    if products:
                        cat_totals: dict[str, int] = {}
                        for p in products:
                            cat = str(p.get("category", "Other"))
                            cat_totals[cat] = cat_totals.get(cat, 0) + int(p.get("stock", 0))
                        cat_df = pd.DataFrame(
                            [{"Category": k, "Units": v} for k, v in sorted(cat_totals.items())]
                        ).set_index("Category")
                        st.bar_chart(cat_df, color="#0D9488", height=220)
                    else:
                        st.caption("No products yet.")

                sub_prod, sub_cust, sub_ord = st.tabs(
                    [
                        f"Products ({len(products)})",
                        f"Customers ({len(customers)})",
                        f"Orders ({len(orders)})",
                    ]
                )
                with sub_prod:
                    q_prod = st.text_input("Filter products", placeholder="Search SKU, name, category...", key="flt_prod")
                    df_p = _format_products_df(products)
                    if q_prod and not df_p.empty:
                        mask = df_p.astype(str).apply(lambda col: col.str.contains(q_prod, case=False, na=False)).any(axis=1)
                        df_p = df_p[mask]
                    st.dataframe(df_p, width="stretch", hide_index=True)

                with sub_cust:
                    q_cust = st.text_input("Filter customers", placeholder="Search ID, name, email, city...", key="flt_cust")
                    df_c = _format_customers_df(customers)
                    if q_cust and not df_c.empty:
                        mask = df_c.astype(str).apply(lambda col: col.str.contains(q_cust, case=False, na=False)).any(axis=1)
                        df_c = df_c[mask]
                    st.dataframe(df_c, width="stretch", hide_index=True)

                with sub_ord:
                    q_ord = st.text_input("Filter orders", placeholder="Search order ID, customer, status...", key="flt_ord")
                    df_o = _format_orders_df(orders)
                    if q_ord and not df_o.empty:
                        mask = df_o.astype(str).apply(lambda col: col.str.contains(q_ord, case=False, na=False)).any(axis=1)
                        df_o = df_o[mask]
                    st.dataframe(df_o, width="stretch", hide_index=True)
            except DatabaseOperationError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Could not load MongoDB overview: {exc}")

    # ------------------------------------------------------------------
    # TAB 3: Immutable Audit Trail
    # ------------------------------------------------------------------
    with tab_audit:
        if not mongo_connected:
            st.warning("Connect to MongoDB to inspect audit logs.")
        else:
            col_filter, key_filter = st.columns([1, 2])
            with col_filter:
                selected_col = st.selectbox(
                    "Collection",
                    options=["All", "products", "customers", "orders"],
                )
            with key_filter:
                record_key_filter = st.text_input(
                    "Record ID (optional)",
                    placeholder="e.g. ELEC-102, CUST-1001, ORD-5003",
                )
            try:
                logs = repository.get_audit_logs(
                    collection_name=None if selected_col == "All" else selected_col,
                    record_key=record_key_filter or None,
                    limit=50,
                )
                if not logs:
                    st.info("No write operations logged yet. Insert or update a record through the chatbot to see live audit history.")
                else:
                    summary_rows = [
                        {
                            "Timestamp (UTC)": str(log.get("timestamp", ""))[:19].replace("T", " "),
                            "Action": str(log.get("action", "")).replace("_", " ").upper(),
                            "Collection": log.get("collection"),
                            "Record Key": log.get("record_key"),
                            "Changed Fields": ", ".join(log.get("changed_fields", [])),
                            "Source": log.get("source"),
                            "Note": log.get("note", ""),
                        }
                        for log in logs
                    ]
                    st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)

                    latest = logs[0]
                    action_raw = str(latest.get("action", "update")).lower()
                    badge_cls = (
                        "audit-insert"
                        if action_raw == "insert"
                        else "audit-status"
                        if action_raw == "status_change"
                        else "audit-update"
                    )
                    st.markdown(
                        f"""
                        <div class="section-card" style="margin-top: 0.75rem;">
                            <span class="audit-badge {badge_cls}">{html.escape(action_raw.replace('_', ' '))}</span>
                            <strong style="margin-left: 0.5rem;">{html.escape(str(latest.get('collection')))} · {html.escape(str(latest.get('record_key')))}</strong>
                            <span style="color:#64748B; font-size:0.8rem; margin-left:0.5rem;">
                                {html.escape(str(latest.get('timestamp', ''))[:19].replace('T', ' '))} UTC
                            </span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    d_left, d_right = st.columns(2)
                    with d_left:
                        st.caption("Before Snapshot")
                        st.json(latest.get("before") or {"info": "New record (no previous state)"}, expanded=True)
                    with d_right:
                        st.caption("After Snapshot")
                        st.json(latest.get("after") or {}, expanded=True)
            except DatabaseOperationError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Could not load audit logs: {exc}")

    st.markdown(
        '<div class="app-footer">StoreDB Assistant · Built with Google ADK, Gemini API, MongoDB &amp; Streamlit</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
