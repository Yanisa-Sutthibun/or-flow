"""📋 ป๊อปอัปเชิญสัมภาษณ์และตอบแบบสอบถาม หลังเข้าสู่ระบบ (มุกกี้สั่ง 24 ธ.ค. 2026)

ขึ้นครั้งเดียวต่อการเข้าสู่ระบบ 1 ครั้ง · พื้นหลังมืดลง · ปิดได้ด้วยปุ่มรับทราบ กากบาท คลิกพื้นหลัง หรือ Esc
ไม่กดอะไร 10 วินาทีหายเอง · ไม่ขึ้นในแอป DEMO จอญาติ จอประจำห้อง · หายเองหลัง 30 ธ.ค. 2026
แก้วันหรือข้อความที่ค่าคงที่ด้านล่างนี้ที่เดียว
"""
import json
from datetime import date, datetime, timedelta, timezone

import streamlit as st

_BKK = timezone(timedelta(hours=7))
_DAYS = [date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)]
_DAY_TH = ['จันทร์', 'อังคาร', 'พุธ', 'พฤหัสบดี', 'ศุกร์', 'เสาร์', 'อาทิตย์']
_SECONDS = 10
_TITLE = '💬 ขอเชิญร่วมให้ความเห็น<br>เกี่ยวกับ OR Flow'
_BODY = 'สัมภาษณ์กลุ่มเล็ก และตอบแบบสอบถาม<br>การใช้งาน OR Flow 10 ข้อ'
_NOTE = 'ผู้วิจัยจะนัดเวลาที่สะดวกอีกครั้งค่ะ'

_CSS = (
    '#orf-iv{position:fixed;inset:0;z-index:2147483000;background:rgba(15,23,42,.62);display:flex;'
    'align-items:center;justify-content:center;padding:16px;animation:orfIvIn .25s ease-out}'
    '#orf-iv *{font-family:Sarabun,"IBM Plex Sans Thai",sans-serif;box-sizing:border-box}'
    '#orf-iv .c{width:100%;max-width:470px;background:#fff;border-radius:16px;overflow:hidden}'
    '#orf-iv .p{padding:22px 24px 16px}#orf-iv .h{display:flex;justify-content:space-between;gap:12px}'
    '#orf-iv .t{font-size:25px;font-weight:700;line-height:1.4;color:#0f172a}'
    '#orf-iv button{cursor:pointer;border-radius:10px}'
    '#orf-iv .x{width:44px;height:44px;flex:none;border:1px solid #cbd5e1;background:#fff;color:#475569;font-size:26px;line-height:1}'
    '#orf-iv .m{font-size:17px;color:#475569;margin:14px 0 8px}#orf-iv .ds{display:flex;gap:10px}'
    '#orf-iv .d{flex:1;text-align:center;background:#f2f8fe;border:1px solid #cfe3f7;border-radius:12px;padding:8px 4px;color:#0b3d70}'
    '#orf-iv .d span{display:block;font-size:17px}#orf-iv .d b{display:block;font-size:36px;font-weight:700;line-height:1.2}'
    '#orf-iv .d.past{background:#f6f8fa;border-color:#e2e8f0;color:#94a3b8}'
    '#orf-iv .b{font-size:19px;line-height:1.6;color:#1e293b;margin:16px 0 4px}#orf-iv .n{font-size:17px;color:#475569;margin-bottom:16px}'
    '#orf-iv .ok{width:100%;height:50px;border:0;background:#1565c0;color:#fff;font-size:19px;font-weight:700}'
    '#orf-iv .s{font-size:15px;color:#64748b;text-align:center;margin-top:10px}'
    '#orf-iv .tr{height:6px;background:#e3f0fb}#orf-iv .tr i{display:block;height:100%;background:#1e88e5;transform-origin:0 50%;'
    'animation:orfIvBar ' + str(_SECONDS) + 's linear forwards}'
    '@media (max-width:480px){#orf-iv .p{padding:18px 18px 14px}#orf-iv .t{font-size:21px}#orf-iv .b{font-size:17px}#orf-iv .b br{display:none}}'
    '@keyframes orfIvIn{from{opacity:0}}@keyframes orfIvBar{to{transform:scaleX(0)}}'
)

# โค้ดนี้ฝังเป็น <script> ของหน้าแม่ ไม่ใช่ของ iframe : บอร์ดรีเฟรชจน iframe หาย ตัวนับก็ยังเดินต่อจนปิดเอง
_JS = (
    '(function(){var o=document.getElementById("orf-iv");if(!o)return;var n=__SEC__,h;'
    'function close(){clearInterval(h);document.removeEventListener("keydown",k);if(o){o.remove();o=null;}}'
    'function k(e){if(e.key==="Escape")close();}document.addEventListener("keydown",k);'
    'o.addEventListener("click",function(e){if(e.target===o||e.target.closest("button"))close();});'
    'h=setInterval(function(){n--;if(n<=0){close();return;}var c=document.getElementById("orf-iv-n");if(c)c.textContent=n;},1000);'
    'var b=o.querySelector(".ok");if(b)b.focus({preventScroll:true});})();'
).replace('__SEC__', str(_SECONDS))


def is_open(today=None) -> bool:
    """ยังอยู่ในช่วงประกาศไหม (ถึงวันสัมภาษณ์วันสุดท้าย เวลาไทย)"""
    return (today or datetime.now(_BKK).date()) <= _DAYS[-1]


def popup_html(today=None) -> str:
    today = today or datetime.now(_BKK).date()
    days = ''.join('<div class="d%s"><span>%s</span><b>%d</b></div>'
                   % (' past' if d < today else '', _DAY_TH[d.weekday()], d.day) for d in _DAYS)
    return ('<div class="c" role="dialog" aria-modal="true" aria-label="ขอเชิญร่วมให้ความเห็นเกี่ยวกับ OR Flow"><div class="p">'
            f'<div class="h"><div class="t">{_TITLE}</div><button class="x" type="button" aria-label="ปิด">&times;</button></div>'
            f'<div class="m">ธันวาคม 2569</div><div class="ds">{days}</div>'
            f'<div class="b">{_BODY}</div><div class="n">{_NOTE}</div>'
            '<button class="ok" type="button">รับทราบ</button>'
            f'<div class="s">ปิดเองใน <span id="orf-iv-n">{_SECONDS}</span> วินาที</div>'
            '</div><div class="tr"><i></i></div></div>')


def queue():
    """เรียกตอนกดเข้าสู่ระบบสำเร็จ : ฝากธงไว้โชว์รอบถัดไปหลัง st.rerun"""
    if is_open():
        st.session_state['_interview_popup'] = True


def show_once():
    """เรียกหลังผ่านด่านรหัส : มีธงจึงโชว์ แล้วล้างธง · มีปัญหาอะไรก็ข้าม งานบนบอร์ดต้องไม่สะดุด"""
    if not st.session_state.pop('_interview_popup', False):
        return
    try:
        if str(st.secrets.get('instance_mode', '')).lower() == 'demo':
            return
    except Exception:
        pass
    try:
        import streamlit.components.v1 as components
        js = lambda s: json.dumps(s).replace('</', '<\\/')
        components.html(
            '<script>try{var D=window.parent.document;if(!D.getElementById("orf-iv")){'
            'var s=D.getElementById("orf-iv-css")||D.head.appendChild(D.createElement("style"));s.id="orf-iv-css";'
            f's.textContent={js(_CSS)};var o=D.createElement("div");o.id="orf-iv";o.innerHTML={js(popup_html())};'
            f'D.body.appendChild(o);var c=D.createElement("script");c.textContent={js(_JS)};D.body.appendChild(c);c.remove();'
            '}}catch(e){}</script>', height=0)
    except Exception as _ex:
        print(f"[interview_popup] ข้าม: {_ex}")
