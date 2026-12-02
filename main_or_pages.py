"""
Main OR — OR Board + Statistics Pages
"""
from contextlib import nullcontext as _nullctx
import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime, timedelta, timezone
import json

# 🕐 เวลามาตรฐานกรุงเทพ — กันเพี้ยนเมื่อ deploy บน server/cloud ต่าง timezone
# (board เดิมใช้ datetime.now() = เวลา server → บน cloud UTC จะคลาด 7 ชม.)
_BKK = timezone(timedelta(hours=7))


def _now():
    """เวลาปัจจุบันโซนกรุงเทพ (naive) — ใช้แทน datetime.now() ทุกที่บนบอร์ด"""
    return datetime.now(_BKK).replace(tzinfo=None)


# ============================================================================
# ⚡ Fragment (perf fix ก.ค. 2026) — st.fragment มีตั้งแต่ streamlit 1.37
# ครอบบอร์ดทั้งก้อนไว้ใน fragment เดียว:
#   • กดปุ่มบนบอร์ด → rerun เฉพาะก้อนบอร์ด (เดิม: rerun ทั้งแอป ×2 ต่อคลิก)
#   • run_every=30 → ดึงบอร์ดกลางแทน streamlit_autorefresh (ที่ rerun ทั้งแอป)
# streamlit เก่า (<1.37): decorator เป็น no-op → พฤติกรรมเดิมทุกอย่าง (มี fallback)
# ============================================================================
from main_or_core import rerun_board as _rerun_board

_HAS_FRAGMENT = hasattr(st, 'fragment')
if _HAS_FRAGMENT:
    _fragment = st.fragment
else:
    def _fragment(*_a, **_k):
        """no-op decorator — streamlit เก่าไม่มี st.fragment"""
        if _a and callable(_a[0]):
            return _a[0]

        def _deco(fn):
            return fn
        return _deco


# ============================================================================
# 💾 Snapshot บอร์ดลงไฟล์ — กันข้อมูลหายเมื่อกด F5 / รีสตาร์ทแอพ
# (ก่อนต่อ Supabase: board อยู่ใน session_state ซึ่งหายเมื่อ reload จริง)
# เก็บเป็น JSON ในเครื่อง 1 ไฟล์/วัน · fail-safe: พังก็ไม่กระทบบอร์ด (try/except)
# ============================================================================
import os as _os
from datetime import date as _date

_SNAPSHOT_PATH = _os.path.join(
    _os.path.dirname(_os.path.abspath(__file__)), 'data', '_board_snapshot.json')


def _ser(v):
    """แปลงค่าใน case ให้เป็น JSON ได้ (datetime/date → marker)
    + รองรับ numpy scalar (.item()) ที่อาจหลุดมาจาก pandas/โมเดล"""
    if isinstance(v, datetime):
        return {'__dt__': v.isoformat()}
    if isinstance(v, _date):
        return {'__d__': v.isoformat()}
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if hasattr(v, 'item'):  # numpy.int64/float64 → Python native
        try:
            return v.item()
        except Exception:
            return str(v)
    return v


def _deser(v):
    """แปลง marker กลับเป็น datetime/date"""
    if isinstance(v, dict) and '__dt__' in v:
        try:
            return datetime.fromisoformat(v['__dt__'])
        except (ValueError, TypeError):
            return None
    if isinstance(v, dict) and '__d__' in v:
        try:
            return _date.fromisoformat(v['__d__'])
        except (ValueError, TypeError):
            return None
    return v


def _board_case_key(d):
    """คีย์ระบุเคสข้ามเครื่อง/ข้าม payload (ใช้ตอน merge) — id ก่อน ไม่มีค่อย composite"""
    cid = d.get('id')
    if cid not in (None, ''):
        return f"id:{cid}"
    return (f"k:{d.get('hn','')}|{d.get('procedure','')}|"
            f"{d.get('sched_hour','')}:{d.get('sched_min','')}")


def _mark_board_dirty(case=None, undo=False):
    """ทำเครื่องหมายว่า 'เครื่องนี้เพิ่งแก้บอร์ดจริง' → ค่อยเซฟ + กัน pull ทับ (CR-2)
    เก็บ id เคสที่แก้ไว้ใน _board_dirty_ids เพื่อ merge ราย-เคสตอนเซฟ

    undo=True → เป็นการกด ↩️ ย้อนสถานะ "โดยตั้งใจ" (11 ส.ค. 2026 · CR-3)
    เคสนั้นจะได้รับอนุญาตให้ดึงสถานะถอยหลังตอน merge ต่างจากการแก้ทั่วไป
    ที่ถูก _merge_case_no_regress กันไว้ (ดูเหตุผลที่ฟังก์ชันนั้น)"""
    try:
        # ⏳ ปุ่มบนบอร์ดอยู่ใน fragment (main() ไม่รันใหม่) → ประทับเวลาใช้งานที่นี่
        #    ไม่งั้นผู้วิจัยที่กำลังทำงานบนบอร์ดจะโดน idle timeout ตัดสิทธิ์ทิ้ง
        import time as _t_act
        st.session_state['_last_activity'] = _t_act.monotonic()
        st.session_state['_board_dirty'] = True
        ids = st.session_state.get('_board_dirty_ids')
        if not isinstance(ids, set):
            ids = set()
        if case is not None and case.get('id') not in (None, ''):
            ids.add(case.get('id'))
        st.session_state['_board_dirty_ids'] = ids
        if undo and case is not None and case.get('id') not in (None, ''):
            uids = st.session_state.get('_board_undo_ids')
            if not isinstance(uids, set):
                uids = set()
            uids.add(case.get('id'))
            st.session_state['_board_undo_ids'] = uids
    except Exception as _dx:
        # ⚠️ เดิมเงียบ (ตรวจระบบข้อ 9) — พลาดที่นี่ = เคสนี้ไม่ถูกทำเครื่องหมายว่าแก้
        #    แล้วตอน merge จะถูกมองว่า "ไม่ได้แก้" ของเครื่องอื่นทับได้ = งานหาย
        print(f"[board] ⚠️ ทำเครื่องหมายเคสที่แก้ไม่สำเร็จ (อาจถูกเขียนทับ): {_dx}")


# ═════════════════════════════════════════════════════════════════════════
# 🚦 CR-3 (11 ส.ค. 2026): กัน "สถานะเคสถอยหลัง" ตอน merge หลายเครื่อง
# ─────────────────────────────────────────────────────────────────────────
# ปัญหาที่เจอตอนตรวจระบบ: merge เดิมเป็น last-writer-wins ราย-เคส
# เครื่องที่เปิดบอร์ดค้างไว้ตั้งแต่เช้า (ยังถือ snapshot เก่า) พอกด ✏️ แก้เวลา
# เคส X ตอนบ่าย จะเขียนทั้งก้อนของเคส X ทับของล่าสุด → สถานะที่เครื่องอื่น
# เพิ่งกด "ผ่าเสร็จ" ถูกดึงกลับเป็น "กำลังผ่าตัด" เงียบ ๆ ไม่มีใครรู้
# ผลทางคลินิก: บอร์ดโกหกว่าห้องยังไม่ว่าง + research_case_log ถูกเขียนย้อน
#
# ทางแก้: เวลารวมเคสเดียวกันจาก 2 เครื่อง ให้ "ขั้นของเคส" เดินหน้าอย่างเดียว
# ส่วนที่คนแก้จริง ๆ (เวลาทำนาย/พยาบาล/หมายเหตุ) ยังรับมาตามปกติ ไม่ทิ้ง
# ยกเว้นการกด ↩️ ที่ตั้งใจย้อน (undo=True) ซึ่งต้องย้อนได้จริงตามเจตนาคน
# ═════════════════════════════════════════════════════════════════════════
_PHASE_RANK = {
    'not_arrived': 0,
    'holding_pre': 1,
    'in_or': 2,
    'holding_post': 3,
    'recovery': 3,      # ปลายทางคู่ขนานของ holding_post — ขั้นเดียวกัน
    'discharged': 4,
    'removed': 5,       # ถูกเอาออกจากบอร์ดแล้ว — ห้ามเคสผีย้อนกลับมา
}

# ช่องที่ "บอกขั้นของเคส" — ถ้าของอีกเครื่องไปไกลกว่า ต้องยกชุดนี้มาทั้งชุด
# (ยกทีละช่องไม่ได้ เดี๋ยวได้สถานะ in_or ที่ไม่มีเวลาเข้าห้อง = บอร์ดเพี้ยน)
_PHASE_FIELDS = ('status', 'time_arrived_holding', 'time_entered_or',
                 'time_exited_or', 'time_discharged', 'actual_duration_min',
                 'or_room_assigned')


def _phase_rank(d) -> int:
    """ขั้นของเคส — สถานะที่ไม่รู้จักถือเป็นขั้นต่ำสุด (ระวังไว้ก่อน)"""
    try:
        return _PHASE_RANK.get(str((d or {}).get('status') or ''), 0)
    except Exception:
        return 0


def _merge_case_no_regress(mine, theirs, allow_undo=False):
    """รวมเคสเดียวกัน 2 เวอร์ชัน โดยขั้นของเคสเดินหน้าอย่างเดียว
    mine = ของเครื่องนี้ · theirs = ของที่อยู่บน DB แล้ว
    คืน dict ที่จะเขียนลง DB + True/False ว่า "กันการถอยหลังไปหรือเปล่า"

    🔔 13 ส.ค. 2026 (ระบบเรียกคิว): การเรียกคิว (call_time) ก็เดินหน้าอย่างเดียว
    เช่นกัน — เครื่องที่ถือ snapshot เก่า (ยังไม่เห็นว่าจอห้องกดกระดิ่งแล้ว)
    แก้เคสเดียวกันแล้วเซฟ ห้ามลบเวลาเรียกทิ้งเงียบ ๆ · ยกเว้นเครื่องนั้นกด
    ↩️ ยกเลิกการเรียกเองโดยตั้งใจ (call_undone — ดู call_queue.apply_undo_call)"""
    from call_queue import merge_call_forward as _call_fwd
    if not theirs:
        return mine, False
    if allow_undo:
        return _call_fwd(mine, theirs), False   # ↩️ ตั้งใจย้อน — เจตนาคนชนะเสมอ
    if _phase_rank(theirs) <= _phase_rank(mine):
        return _call_fwd(mine, theirs), False   # ของเราไม่เก่ากว่า → ใช้ของเราทั้งก้อน
    # ของบน DB เดินไปไกลกว่า: คงขั้น/เวลาของ DB ไว้ แต่ยังรับสิ่งที่เราแก้จริง
    out = dict(mine)
    for k in _PHASE_FIELDS:
        if k in theirs:
            out[k] = theirs[k]
        else:
            out.pop(k, None)
    return _call_fwd(out, theirs), True


def _mask_nurse_name(name):
    """🔒 mask ชื่อพยาบาลก่อนขึ้น cloud → 'ชื่อต้น + อักษรแรกนามสกุล.'
    เช่น 'กนกวรรณ มีแก้ว' -> 'กนกวรรณ ม.' (เผื่อข้อมูลเก่ามียศติดมา ตัดยศออกก่อน)"""
    import re as _re
    s = str(name or '').strip()
    if not s:
        return s
    s = _re.sub(r'^ว่าที่\s*', '', s)   # ตัด 'ว่าที่' นำหน้ายศ
    for t in ('นางสาว', 'นาง', 'นาย', 'ด.ช.', 'ด.ญ.', 'น.ส.'):
        if s.startswith(t):
            s = s[len(t):]
            break
    else:
        m = _re.match(r'^((?:[ก-ฮ]{1,2}\.)+)', s)   # ยศตำรวจ เช่น พ.ต.ท. จ.ส.ต.
        if m:
            s = s[m.end():]
    s = _re.sub(r'^(หญิง|ชาย)\s*', '', s).strip()
    parts = s.split()
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1][0]}."
    return parts[0] if parts else s


def _toast_ok(msg="อัปเดตแล้ว ✓"):
    """🎨 demo (2 ส.ค. 2026): ตอบรับทันทีทุกปุ่ม (Doherty Threshold) —
    production เงียบตามเดิม รอผลประเมินผู้ทรงก่อนค่อยยกไป
    🐛 3 ส.ค. 2026: st.toast ตรง ๆ ถูก rerun_board() บรรทัดถัดไปกลืนทุกครั้ง
    (rerun ทิ้ง output ของรอบปัจจุบัน) → ฝากข้อความใน session แล้วให้
    _flush_toast() โชว์ตอนต้นรอบถัดไปแทน — ตายังเห็นเป็น 'ทันที' เหมือนเดิม
    🔊 9 ส.ค. 2026 (มุคกี้สั่ง): เสียง "กดสำเร็จ" ผูกกับจุดนี้ด้วย — ต่างจาก toast
    ข้อความ (demo เท่านั้น) เสียงเล่นทุก instance ทั้ง demo และ production
    📘 16 ก.ย. 2026 (มุกกี้สั่ง): snackbar เปิดทุก instance แล้ว — ตรงคู่มือ 1.5
    "กดปุ่มบนตารางผ่าตัด จะมีป้ายพร้อมเสียงขึ้นมา" """
    _queue_sound('ok')
    st.session_state['_pending_toast'] = msg


def _flush_toast():
    """โชว์ toast ที่ฝากไว้ก่อน rerun — เรียกที่ต้นทุก fragment ที่มีปุ่ม
    🐛 3 ส.ค. 2026: st.toast รุ่นใหม่กลายเป็นการ์ดมุมบน+ปุ่มปิด (ดูเป็น popup)
    → ทำ snackbar เองด้วย CSS: ป้ายเล็กมุมล่างขวา เด้งขึ้น ~3 วิ จางหายเอง"""
    _msg = st.session_state.pop('_pending_toast', None)
    if _msg:
        try:
            import html as _html
            st.markdown(
                f'<div class="or-toast">{_html.escape(str(_msg))}</div>'
                '<style>'
                '.or-toast{position:fixed;bottom:84px;right:26px;z-index:99999;'
                'background:#1f2937;color:#fff;padding:11px 24px;'
                'border-radius:10px;font-size:18px;font-weight:600;'
                'box-shadow:0 4px 16px rgba(0,0,0,.28);pointer-events:none;'
                'animation:orTIn .25s ease, orTOut .5s ease 2.8s forwards;}'
                '@keyframes orTIn{from{opacity:0;transform:translateY(16px)}'
                'to{opacity:1;transform:none}}'
                '@keyframes orTOut{to{opacity:0;transform:translateY(10px);'
                'visibility:hidden}}'
                '</style>',
                unsafe_allow_html=True)
        except Exception:
            pass


def _toast_err_sound():
    """🔊 9 ส.ค. 2026 (มุคกี้สั่ง): เสียง "กดไม่สำเร็จ" — ผูกเฉพาะจุดที่มี
    st.warning ติดปุ่มบนบอร์ดอยู่แล้ว (ห้องปิด/ห้องไม่ว่าง) ไม่แตะ silent-fail
    ของ background save (research_log/override_log ฯลฯ) ซึ่งตั้งใจให้เงียบ
    เล่นทันที (ไม่ queue) เพราะจุดพวกนี้ return ก่อนถึง _rerun_board() —
    ไม่มีรอบถัดไปให้ _flush_sound() มาเล่นแทน"""
    _play_sound_now('err')


def _queue_sound(kind):
    """ฝากคิวเสียงไว้เล่นตอนต้นรอบถัดไป (เหมือน _pending_toast) — เล่นทุก
    instance ไม่ผูกกับ instance_mode ต่างจาก toast ข้อความ"""
    st.session_state['_pending_sound'] = kind


def _flush_sound():
    """เล่นเสียงที่ฝากไว้ก่อน rerun (คู่กับ _flush_toast) — เรียกที่ต้นทุก
    fragment ที่มีปุ่ม"""
    _kind = st.session_state.pop('_pending_sound', None)
    if _kind in ('ok', 'err'):
        _play_sound_now(_kind)


def _play_sound_now(kind):
    """เล่นเสียงจริงผ่าน Web Audio (ไม่ใช้ไฟล์เสียง) — ok = ไล่ขึ้น 2 โน้ตนุ่ม ·
    err = ไล่ลง 2 โน้ตทึบกว่า สไตล์คลาสสิก ตั้งใจให้สั้น/เบากว่าเสียง alarm
    เครื่องมอนิเตอร์ในห้องผ่าตัดจริง (ซึ่งมักเป็นบี๊บรัว 3 ครั้ง) กันสับสน"""
    _tones = [660, 880] if kind == 'ok' else [392, 261.6]
    _wave = 'sine' if kind == 'ok' else 'triangle'
    _step = 0.09 if kind == 'ok' else 0.13
    try:
        components.html(
            "<script>try{"
            "var ctx=new (window.AudioContext||window.webkitAudioContext)();"
            f"var now=ctx.currentTime,tones={_tones},wave='{_wave}',step={_step};"
            "tones.forEach(function(f,i){"
            "var o=ctx.createOscillator(),g=ctx.createGain();"
            "o.type=wave;o.frequency.value=f;"
            "g.gain.setValueAtTime(0, now+i*step);"
            "g.gain.linearRampToValueAtTime(0.18, now+i*step+0.01);"
            "g.gain.exponentialRampToValueAtTime(0.001, now+i*step+0.2);"
            "o.connect(g);g.connect(ctx.destination);"
            "o.start(now+i*step);o.stop(now+i*step+0.24);});"
            "}catch(e){}</script>",
            height=0)
    except Exception:
        pass


def apply_finish(cases, idx, R, dest):
    """🏁 state machine กลาง: ผ่าเสร็จ → ห้องรับ-ส่ง/พักฟื้น (สกัดจาก _do_finish
    2 ส.ค. 2026) — จอบอร์ดและจอห้องแบบโฟกัส (demo) เรียกเส้นทางเดียวกัน
    ไม่ก๊อบ logic ซ้ำ · คืน True เมื่อเปลี่ยนสถานะสำเร็จ (ผู้เรียกจัดการ rerun เอง)"""
    if cases[idx].get('status') != 'in_or':
        return False  # กันกดรัว (สถานะแสดงผลอาจเป็น 'เกินเวลา' แต่ค่าจริงคือ in_or)
    now = _now()
    cases[idx]['time_exited_or'] = now
    if cases[idx].get('time_entered_or'):
        _dur = (now - cases[idx]['time_entered_or']).total_seconds() / 60
        # กันเวลาติดลบ (เผื่อ clock เครื่องเพี้ยน) — clamp ขั้นต่ำ 1 นาที
        cases[idx]['actual_duration_min'] = max(int(_dur), 1)
    cases[idx]['status'] = 'recovery' if dest == 'ห้องพักฟื้น' else 'holding_post'
    _rk = R if R else 1
    st.session_state.or_rooms.setdefault(_rk, {}).update(
        {'status': 'ว่าง', 'current_case': None, 'start_time': None})
    st.session_state.statistics['completed_cases'] += 1
    record = {
        'timestamp': now.isoformat(),
        'case_id': cases[idx].get('id'),
        'procedure': cases[idx].get('procedure'),
        'surgeon': cases[idx].get('surgeon'),
        'division': cases[idx].get('division', '75'),
        'age': cases[idx].get('age'),
        'op_hour': cases[idx].get('op_hour'),
        'scrub': cases[idx].get('scrub_nurse', ''),
        'circ': cases[idx].get('circ_nurse', ''),
        'ai_predicted_min': cases[idx].get('ai_predicted_min', cases[idx].get('predicted_min')),
        'user_override_min': cases[idx].get('user_override_min'),
        'actual_duration_min': cases[idx].get('actual_duration_min'),
        'wait_min': cases[idx].get('wait_min', 0),
        'room': R if R else 1,
    }
    st.session_state.statistics['case_history'].append(record)
    # 🧪 เคส Demo ไม่บันทึกลงไฟล์สถิติสะสม — กันข้อมูลทดลองปนผลวิจัย
    if not cases[idx].get('_demo'):
        try:
            from main_or_core import append_case_history
            append_case_history(record)
        except Exception as ex:
            st.warning(f"บันทึก history ไม่สำเร็จ: {ex}")
    # เติมเวลาจริงเข้า override_log (ถ้าเคสนี้เคยถูกแก้เวลา) — เทียบ คน vs AI
    try:
        from main_or_db import complete_override
        complete_override(cases[idx], cases[idx].get('actual_duration_min'))
    except Exception as _ex:
        print(f"[override_log] complete_override ล้มเหลว: {_ex}")
    # 🕶️ shadow: thesis_ML_v2 ทำนายเทียบเงียบ ๆ (fail-safe ในตัว · demo ข้ามเอง)
    try:
        from shadow_v2 import log_shadow
        log_shadow(cases[idx], cases[idx].get('actual_duration_min'))
    except Exception as _sx:
        print(f"[shadow_v2] ข้าม: {_sx}")
    try:    # 📊 ตารางวิจัยถาวร — AI vs actual + override + ปลายทางออก
        from research_log import log_case_state
        log_case_state(cases[idx])
    except Exception as _rx:
        print(f"[research_log] ข้าม: {_rx}")
    _mark_board_dirty(cases[idx])   # CR-2
    return True


def auto_finish_room(cases, idx, R, rid):
    """🔁 29 พ.ย. 2026 (มุคกี้สั่ง : ลดการกด): ก่อนเคส idx เข้าห้อง R ถ้ายังมีเคสอื่นในห้อง R
    สถานะกำลังผ่า (ลืมกดเสร็จ) ให้กดเสร็จแทนผ่าน apply_finish (side effect ครบ : ห้อง ตัวนับ log วิจัย)
    เวลาออกห้องของเคสเดิม = เวลาที่เคสใหม่เข้า (ประมาณ) ติดธง auto_finished ไว้ให้รู้ว่าระบบปิดเอง
    เวลาผ่าตัดจริงที่ใช้วิเคราะห์มาจากไฟล์ intraop ไม่ใช่จากปุ่ม · คืนจำนวนเคสที่ปิดให้"""
    if not R:
        return 0
    n = 0
    for j, c in enumerate(cases):
        if j != idx and c.get('status') == 'in_or' and rid(c) == R:
            c['auto_finished'] = True
            if apply_finish(cases, j, R, 'ห้องรับ-ส่ง'):
                n += 1
            else:
                c.pop('auto_finished', None)
    return n


AUTO_DISCHARGE_HOURS = 3      # 🧹 29 พ.ย. 2026 (มุคกี้เคาะ): เสร็จแล้วค้างเกิน 3 ชั่วโมง = จำหน่ายเอง


def apply_auto_discharge(cases, now=None, hours=AUTO_DISCHARGE_HOURS):
    """🧹 29 พ.ย. 2026 (มุคกี้สั่ง : ลดการกด): เคสที่กดเสร็จแล้ว (รอจำหน่าย) ค้างเกิน hours ชั่วโมง
    นับจากเวลาออกห้อง → ย้ายเป็นจำหน่ายให้เอง · ไม่ใส่เวลาจำหน่าย (ไม่รู้เวลาจริง ไม่ให้ wait_post เพี้ยน)
    ติดธง auto_discharged · คืน list เคสที่เปลี่ยน (ผู้เรียก mark dirty เพื่อเซฟขึ้นบอร์ดกลาง)"""
    now = now or _now()
    out = []
    for c in cases:
        if c.get('status') not in ('holding_post', 'recovery'):
            continue
        ex = c.get('time_exited_or')
        if ex is None or not hasattr(ex, 'hour'):
            continue
        try:
            if (now - ex).total_seconds() < hours * 3600:
                continue
        except TypeError:      # naive กับ aware ปนกัน : ข้ามดีกว่าเดา
            continue
        c['status'] = 'discharged'
        c['time_discharged'] = None
        c['auto_discharged'] = True
        out.append(c)
    return out


def apply_edit_entered(c, new_t, now=None):
    """🕒 15 พ.ย. 2026 (มุกกี้สั่ง): แก้เวลาเข้าห้องเมื่อกดปุ่มช้ากว่าความจริง
    new_t = datetime.time (ชั่วโมง:นาที ของวันเดียวกับที่กดเข้าห้อง)
    คืน '' ถ้าสำเร็จ หรือข้อความเหตุผลถ้าไม่รับ (ไม่แตะเคสเลย)
    กติกา: เฉพาะเคสกำลังผ่า · ไม่เกินเวลาปัจจุบัน · ไม่ก่อนเวลารับเข้า
    เวลาที่กดปุ่มจริงครั้งแรกเก็บไว้ที่ time_entered_or_pressed (ไม่ถูกทับเมื่อแก้ซ้ำ)
    แล้ว upsert research_case_log ให้มีทั้งเวลาที่แก้และเวลาที่กดจริง"""
    if c.get('status') != 'in_or':
        return 'แก้เวลาเข้าห้องได้เฉพาะเคสที่กำลังผ่า'
    ent = c.get('time_entered_or')
    if ent is None or not hasattr(ent, 'hour'):
        return 'เคสนี้ยังไม่มีเวลาเข้าห้อง'
    now = now or _now()
    new_dt = ent.replace(hour=new_t.hour, minute=new_t.minute, second=0, microsecond=0)
    if (new_dt.hour, new_dt.minute) == (ent.hour, ent.minute):
        return ''
    if new_dt > now:
        return 'เวลาเข้าห้องต้องไม่เกินเวลาปัจจุบัน'
    arr = c.get('time_arrived_holding')
    if arr is not None and hasattr(arr, 'hour'):
        if new_dt < arr.replace(second=0, microsecond=0):
            return f'เวลาเข้าห้องต้องไม่ก่อนเวลารับเข้า ({arr.strftime("%H:%M")} น.)'
    elif (ent - new_dt) > timedelta(minutes=180):
        return 'ย้อนเวลาเข้าห้องได้ไม่เกิน 3 ชั่วโมง'
    c.setdefault('time_entered_or_pressed', ent)
    c['time_entered_or'] = new_dt
    try:
        _rk = c.get('or_room_assigned') or 1
        _rm = st.session_state.or_rooms.get(_rk)
        if isinstance(_rm, dict):
            _rm['start_time'] = new_dt
    except Exception:
        pass
    try:
        from research_log import log_case_state
        log_case_state(c)
    except Exception as _rx:
        print(f"[research_log] ข้าม: {_rx}")
    return ''


def apply_undo_finish(cases, idx):
    """↩️ state machine กลาง: ย้อนผลการกดเสร็จ (holding_post/recovery → in_or)
    สกัดจาก _do_undo (2 ส.ค. 2026) — บอร์ดและจอโฟกัส (demo) ใช้เส้นทางเดียวกัน
    ครบทุก side effect: ห้อง/ตัวนับ/history/override_log/research upsert"""
    c = cases[idx]
    if c.get('status') not in ('holding_post', 'recovery'):
        return False
    c['status'] = 'in_or'
    c['time_exited_or'] = None
    c['actual_duration_min'] = None
    st.session_state.statistics['completed_cases'] = max(
        st.session_state.statistics['completed_cases'] - 1, 0)
    _rk = c.get('or_room_assigned') or 1
    st.session_state.or_rooms.setdefault(_rk, {}).update(
        {'status': 'กำลังผ่าตัด', 'current_case': c,
         'start_time': c.get('time_entered_or')})
    _hist = st.session_state.statistics.get('case_history', [])
    for _i in range(len(_hist) - 1, -1, -1):
        if (_hist[_i].get('case_id') == c.get('id')
                and _hist[_i].get('procedure') == c.get('procedure')):
            _hist.pop(_i)
            break
    # ลบแถวที่เพิ่งบันทึกออกจากไฟล์ CSV history ด้วย (สถิติ Top-N ไม่เพี้ยน)
    try:
        from main_or_core import remove_last_case_history
        remove_last_case_history(c.get('id'), c.get('procedure'))
    except Exception as _ex:
        print(f"[history] remove_last_case_history ล้มเหลว: {_ex}")
    # ล้างเวลาจริงใน override_log ด้วย — เคสกลับไปกำลังผ่า
    try:
        from main_or_db import reset_override_actual
        reset_override_actual(c)
    except Exception as _ex:
        print(f"[override_log] reset_override_actual ล้มเหลว: {_ex}")
    try:    # 📊 research upsert — สถานะ/เวลาย้อนกลับให้ตรงจริง
        from research_log import log_case_state
        log_case_state(c)
    except Exception as _rx:
        print(f"[research_log] ข้าม: {_rx}")
    _mark_board_dirty(c, undo=True)   # 🚦 CR-3: ↩️ ที่ตั้งใจ — ย้อนขั้นได้ตอน merge
    return True


def _save_board_snapshot(cases):
    """บันทึกบอร์ดปัจจุบันลง DB กลาง + ไฟล์ local — ไม่ throw
    🔒 mask ชื่อ/HN **เสมอ ไม่มีข้อยกเว้น** (นโยบาย 11 มิ.ย. 2026 · มาตรา 3.6.4):
    ชื่อ = คำนำหน้า+ชื่อต้น+นามสกุลย่อ · HN = 4 ตัวท้าย — ทั้ง Supabase และไฟล์ local
    🔁 optimistic concurrency (CR-2): ใส่ version + merge ราย-เคส ก่อนเขียน —
    ถ้าเครื่องอื่นเขียนแซงหลังเราโหลด จะ merge เฉพาะเคสที่เครื่องนี้แก้ทับบนของล่าสุด
    ไม่ทับทั้งกระดาน (กันงานของเครื่องอื่นหายเงียบ)"""
    try:
        from main_or_db import mask_patient_name, mask_hn
        today = _now().date().isoformat()
        out = []
        for c in cases:
            d = {k: _ser(val) for k, val in c.items()}
            if d.get('name'):
                d['name'] = mask_patient_name(d['name'])
            if d.get('hn'):
                d['hn'] = mask_hn(d['hn'])
            # หมายเหตุ: ชื่อแพทย์ (surgeon) "โชว์จริง" บนบอร์ด — ทีม OR ต้องรู้ว่าใครผ่า
            #   Supabase อยู่หลัง credentials+รหัสแอป (ไม่ใช่สาธารณะ) จึงเก็บได้ตามการใช้งานจริง
            for _nk in ('scrub_nurse', 'circ_nurse'):   # 🔒 พยาบาล: ย่อตามที่ผู้ใช้เลือกไว้
                if d.get(_nk):
                    d[_nk] = _mask_nurse_name(d[_nk])
            d.pop('procnote', None)   # 🔒 free text จาก HIS ไม่ขึ้น cloud (data minimization)
            out.append(d)

        # ---- optimistic concurrency: อ่านสถานะ DB ล่าสุดก่อนเขียน ----
        base_ver = int(st.session_state.get('_board_base_version', 0) or 0)
        dirty_ids = {str(x) for x in st.session_state.get('_board_dirty_ids', set())}
        undo_ids = {str(x) for x in st.session_state.get('_board_undo_ids', set())}
        merged, new_ver = out, base_ver + 1
        _guarded = 0        # 🚦 CR-3: กันการถอยหลังไปกี่เคสในรอบนี้
        try:
            from main_or_db import load_board_state
            _s = load_board_state(today)
            if _s:
                _dbp = json.loads(_s)
                db_ver = int(_dbp.get('version', 0) or 0)
                if _dbp.get('date') == today and db_ver > base_ver:
                    # มีเครื่องอื่นเขียนแซง → merge ราย-เคส (เริ่มจากของ DB ล่าสุด)
                    by_key = {_board_case_key(d): d for d in _dbp.get('cases', [])}
                    overlay_all = not dirty_ids   # งานเป็นชุด (upload) → ของเราชนะ
                    for d in out:
                        k = _board_case_key(d)
                        if overlay_all or str(d.get('id')) in dirty_ids or k not in by_key:
                            # 🚦 CR-3: ขั้นของเคสเดินหน้าอย่างเดียว (ยกเว้น ↩️ ที่ตั้งใจ)
                            _row, _blocked = _merge_case_no_regress(
                                d, by_key.get(k),
                                allow_undo=(str(d.get('id')) in undo_ids))
                            if _blocked:
                                _guarded += 1
                                print(f"[snapshot] 🚦 กันสถานะถอยหลัง: เคส {k} "
                                      f"({d.get('status')} ← คงของล่าสุด "
                                      f"{by_key.get(k, {}).get('status')})")
                            by_key[k] = _row
                    merged, new_ver = list(by_key.values()), db_ver + 1
                elif db_ver >= base_ver:
                    new_ver = db_ver + 1
        except Exception as _mx:
            print(f"[snapshot] merge ข้าม (เขียนตรง): {_mx}")
        if _guarded:
            # บอกคนหน้าเครื่องตรง ๆ ว่าของที่เขาเห็นไม่ใช่ของล่าสุดแล้ว
            st.session_state['_board_merge_notice'] = _guarded

        payload = {
            'date': today,
            'pii_kept': False,   # คงคีย์ไว้เข้ากันได้กับ payload เก่า — False เสมอ
            'version': new_ver,
            'saved_at': _now().isoformat(),
            'cases': merged,
        }
        payload_str = json.dumps(payload, ensure_ascii=False, default=str)  # default=str = ตาข่ายกันพัง
        # 🖥️ บอร์ดกลาง: เขียนลง DB (app_settings) → ทุกเครื่อง/ผู้บริหารเห็นชุดเดียวกัน
        _saved = False
        try:
            from main_or_db import save_board_state
            _ok = save_board_state(today, payload_str)
            if _ok:
                _saved = True
                st.session_state['_board_base_version'] = new_ver  # ซิงก์แล้ว = ฐานใหม่
                st.session_state['_board_dirty_ids'] = set()        # ล้างหลังเซฟสำเร็จ
                st.session_state['_board_undo_ids'] = set()         # 🚦 CR-3: ล้างพร้อมกัน
                st.session_state['_board_db_fail'] = 0              # 🔌 M-09: เซฟสำเร็จ → รีเซ็ตตัวนับ
            else:
                # 🔌 M-09: เซฟล้มเหลว (return False) — นับไว้ ไม่เคลม "ซิงก์แล้ว"
                st.session_state['_board_db_fail'] = st.session_state.get('_board_db_fail', 0) + 1
        except Exception as _dx:
            st.session_state['_board_db_fail'] = st.session_state.get('_board_db_fail', 0) + 1
            print(f"[snapshot] DB save ล้มเหลว (ใช้ local แทน): {_dx}")
        # ไฟล์ local = backup + โหมด offline (db_mode=sqlite เครื่องเดียว)
        _os.makedirs(_os.path.dirname(_SNAPSHOT_PATH), exist_ok=True)
        with open(_SNAPSHOT_PATH, 'w', encoding='utf-8') as f:
            f.write(payload_str)
        if not _saved:
            try:
                from db_connection import IS_SQLITE as _is_sqlite
            except Exception:
                _is_sqlite = True
            if _is_sqlite:
                _saved = True   # โหมดเครื่องเดียว: ไฟล์ local = สำเร็จ (ไม่มีบอร์ดกลาง)
        return _saved
    except Exception as _ex:
        print(f"[snapshot] save ล้มเหลว: {_ex}")
        return False


def _load_board_snapshot():
    """โหลด snapshot บอร์ด 'วันนี้' — อ่าน DB (บอร์ดกลาง) ก่อน → fallback ไฟล์ local
    คืน None ถ้าไม่มี/เป็นของวันอื่น (กันกู้ของเมื่อวาน)"""
    _today = _now().date().isoformat()
    try:
        payload = None
        # 🖥️ บอร์ดกลาง: อ่านจาก DB ก่อน (เห็นสถานะที่เครื่องอื่นกดล่าสุด)
        try:
            from main_or_db import load_board_state
            _s = load_board_state(_today)
            if _s:
                payload = json.loads(_s)
        except Exception as _dx:
            print(f"[snapshot] DB load ล้มเหลว: {_dx}")
        # fallback: ไฟล์ local (offline / DB ใช้ไม่ได้)
        if payload is None:
            if not _os.path.exists(_SNAPSHOT_PATH):
                return None
            with open(_SNAPSHOT_PATH, 'r', encoding='utf-8') as f:
                payload = json.load(f)
        if payload.get('date') != _today:
            return None  # ของวันอื่น — อย่ากู้
        try:
            st.session_state['_snap_pii_kept'] = bool(payload.get('pii_kept', False))
            # 🔁 CR-2: จำ version ที่เพิ่งโหลด = ฐานสำหรับ optimistic concurrency ตอนเซฟ
            st.session_state['_board_base_version'] = int(payload.get('version', 0) or 0)
            # 🎬 12 ส.ค. 2026: เวลาที่ "มีคนกดปุ่มครั้งล่าสุด" — บอร์ดเซฟเฉพาะตอน
            #    dirty จริง (ไม่ได้เซฟทุก tick) ค่านี้จึงเป็นเวลาใช้งานจริง ไม่ใช่เวลาเปิดจอ
            st.session_state['_snap_saved_at'] = payload.get('saved_at')
        except Exception:
            pass
        return [{k: _deser(val) for k, val in c.items()}
                for c in payload.get('cases', [])]
    except Exception as _ex:
        print(f"[snapshot] load ล้มเหลว: {_ex}")
        return None


def _board_is_demo_set(cases):
    """บอร์ดที่ดึงกลับมาจากบอร์ดกลาง เป็น 'ชุดสาธิต' อยู่หรือเปล่า
    (12 ส.ค. 2026 · มุคกี้แจ้ง): ธง _or_demo อยู่แค่ใน session_state — ปิดเครื่อง
    แล้วล็อกอินใหม่ = session ใหม่ ธงหาย แต่เคสสาธิตยังอยู่บนบอร์ดกลาง
    จึงต้องกู้ธงจาก "เนื้อบอร์ด" แทน · ใช้ any ไม่ใช่ all เพราะบนแอป DEMO
    ผู้ทรงเพิ่มเคส walk-in เองได้ระหว่างสาธิต (เคสที่พิมพ์เองไม่มีธง _demo)"""
    return bool(cases) and any(bool(c.get('_demo')) for c in cases)


def _sync_demo_flag_from_board(cases, is_demo_instance):
    """กู้ธง 🎬 สาธิต ให้ตรงกับบอร์ดที่เพิ่งดึงจากบอร์ดกลาง — คืน True ถ้าเพิ่งเปิดให้
    ⚠️ เปิดได้อย่างเดียว ห้ามปิดอัตโนมัติ: การปิดสาธิตจะล้างบอร์ดกลางทิ้ง
    (clear_board_state) จอที่ดึงข้อมูลช้ากว่าจะพากันล้างบอร์ดของคนอื่น —
    การปิดต้องมาจากคนกดปุ่ม ⏹️ เท่านั้น"""
    if not is_demo_instance or st.session_state.get('_or_demo'):
        return False
    if not _board_is_demo_set(cases):
        return False
    st.session_state['_or_demo'] = True
    return True


def _demo_switch_others_online():
    """มีเครื่องอื่นเปิด OR Flow ค้างอยู่กี่เครื่องตอนนี้ (0 = กดสวิตช์สาธิตได้เลย)
    อ่านไม่ได้ = 0 โดยตั้งใจ (ดู presence.others_online) ห้ามขวางการใช้งาน"""
    try:
        from presence import others_online
        return int(others_online())
    except Exception as _px:
        print(f"[demo] นับเครื่องออนไลน์ไม่ได้ ({type(_px).__name__}): {_px}")
        return 0


def _render_demo_switch_confirm(action, demo_on):
    """กล่องยืนยันก่อนสลับสวิตช์สาธิต เมื่อมีเครื่องอื่นเปิดค้างอยู่
    (มุคกี้สั่ง 12 ส.ค. 2026): ปุ่มนี้เขียนทับ "บอร์ดกลาง" ที่ทุกจอใช้ร่วมกัน
    ผู้ทรงคุณวุฒิที่กดเล่นอยู่คนละเครื่องจะโดนล้าง/รีเซ็ตใส่หน้าโดยไม่รู้ตัว
    → ไม่มีใครออนไลน์ = กดผ่านเลยเหมือนเดิม · มีคนอยู่ = ถามก่อนหนึ่งจังหวะ

    ใช้กล่องยืนยันในหน้าแทน st.dialog เพราะบอร์ดอยู่ใน fragment ที่เด้งเองทุก 30 วิ
    และโปรเจกต์นี้ยังไม่ได้ใช้ dialog ที่ไหนเลย (เสี่ยงน้อยกว่า) · คืนค่า _demo_on ที่จะใช้ต่อ"""
    _n = int(st.session_state.get('_demo_switch_others') or 0)
    if action == 'off':
        _what = ("ปิดโหมดสาธิตจะล้างเคสสาธิตออกจากทุกจอทันที "
                 "รวมถึงสิ่งที่เครื่องอื่นกำลังกดค้างอยู่")
        _yes = "⏹️ ยืนยัน ปิดโหมดสาธิต"
    else:
        _what = ("เปิดโหมดสาธิตจะสร้างชุดเคสจำลองใหม่ทับบอร์ดของทุกจอ "
                 "สิ่งที่เครื่องอื่นกดไว้จะหายทั้งหมด")
        _yes = "🎬 ยืนยัน เปิดโหมดสาธิต"
    st.warning(f"⚠️ ตอนนี้มีอีก {_n} เครื่องเปิด OR Flow อยู่ : {_what}")
    _c_yes, _c_no = st.columns(2)
    with _c_yes:
        if st.button(_yes, key="orboard_demo_confirm_yes", width='stretch'):
            st.session_state.pop('_demo_switch_confirm', None)
            st.session_state.pop('_demo_switch_others', None)
            return action == 'on'
    with _c_no:
        if st.button("ยกเลิก", key="orboard_demo_confirm_no", width='stretch'):
            st.session_state.pop('_demo_switch_confirm', None)
            st.session_state.pop('_demo_switch_others', None)
            _rerun_board()
    return demo_on


def _demo_switch_pressed(action, demo_on):
    """กดสวิตช์สาธิตแล้ว: ไม่มีเครื่องอื่น = ทำเลย · มีเครื่องอื่น = ขอยืนยันก่อน
    คืนค่า _demo_on ที่จะใช้ต่อ (ยังไม่เปลี่ยนถ้าต้องถามก่อน)"""
    _n = _demo_switch_others_online()
    if _n <= 0:
        return action == 'on'
    st.session_state['_demo_switch_confirm'] = action
    st.session_state['_demo_switch_others'] = _n
    _rerun_board()
    return demo_on


DEMO_IDLE_RESET_MIN = 60      # 🎬 มุกกี้เลือก 12 ส.ค. 2026 (เผื่อเวลาอ่านคู่มือ/นั่งดูเฉย ๆ)


def _demo_board_idle_min(saved_at, now):
    """ชุดสาธิตบนบอร์ดกลางถูกกดปุ่มครั้งล่าสุดมาแล้วกี่นาที
    คืน None ถ้าอ่านเวลาไม่ได้ — ผู้เรียกต้องแปลว่า 'ไม่รู้ = อย่ารีเซ็ต' (fail-safe)"""
    if not saved_at:
        return None
    try:
        ts = (saved_at if isinstance(saved_at, datetime)
              else datetime.fromisoformat(str(saved_at)))
    except (ValueError, TypeError):
        return None
    # _now() ของโปรเจกต์เป็นเวลาไทยแบบ "ไม่มี tzinfo" (ดูหัวไฟล์) — ถ้า payload
    # ติด timezone มาด้วย (บิลด์เก่า/เครื่องอื่น) ลบกันตรง ๆ จะ TypeError แล้วเงียบ
    # ทั้งสองฝั่งเป็นเวลาไทยอยู่แล้ว จึงปรับให้เทียบกันได้แทนที่จะยอมแพ้
    if (ts.tzinfo is None) != (now.tzinfo is None):
        ts = ts.replace(tzinfo=now.tzinfo)
    return (now - ts).total_seconds() / 60.0


def _should_refresh_demo_board(cases, is_demo_instance, saved_at, now):
    """ถึงเวลาสร้างชุดสาธิตใหม่ทับของเดิมหรือยัง
    ═══════════════════════════════════════════════════════════════════
    ทำไมต้องมี (มุกกี้สั่ง 12 ส.ค. 2026): เคสสาธิตถูกสร้างโดยอิงเวลา "ตอนกดเปิด"
    (เช่น OR3 เข้าห้องมาแล้ว 40% ของเวลาที่ทำนาย) ทิ้งค้างไว้ข้ามชั่วโมง เคสที่
    ยังผ่าอยู่จะเลยเวลาทำนายไปไกล → บอร์ดแดงยกแถว + หน้าบริหารขึ้นเตือนเกินเวลารัว
    ผู้ทรงที่เปิดเข้ามาทีหลังจะเห็นภาพที่ไม่ใช่ของจริง

    เกณฑ์ 'ค้าง' นับจากการกดปุ่มครั้งล่าสุดของทุกเครื่อง ไม่ใช่เวลาที่เปิดจอทิ้งไว้
    (บอร์ดเซฟขึ้น DB เฉพาะตอนมีคนกดจริง) → ใครกำลังใช้อยู่จะไม่ถูกรีเซ็ตใส่หน้า"""
    if not is_demo_instance or not _board_is_demo_set(cases):
        return False
    idle = _demo_board_idle_min(saved_at, now)
    if idle is None:
        return False                     # อ่านเวลาไม่ได้ = ไม่รู้ → อย่าไปล้างของใคร
    return idle >= DEMO_IDLE_RESET_MIN


def _or_board_demo():
    """เคสสาธิต Main OR — สร้างจาก demo_cases_data.DEMO_POOL (28 ก.ค. 2026)
    ═══════════════════════════════════════════════════════════════════
    ที่มา: ตารางผ่าตัดจริง 5 วัน (13-17 ก.ค. 69) mix แบบ "ห้องละหนึ่งวัน"
    → คง pattern แพทย์ประจำวัน · mask ครบ (แพทย์ = รหัส "แพทย์ A-K" /
    ผู้ป่วย = ชื่อสมมติ + นามสกุลเป็นเลข เช่น "สมชาย 3" / HN ปลอม — 16 พ.ย. 2026 มุกกี้สั่ง · เดิมรหัส "ผู้ป่วยทดสอบ NN")
    แต่หัตถการ+วินิจฉัย+ASA/BMI คงจริง → ทำนายด้วยโมเดลจริง
    ตอนเปิดสาธิต (ส่ง SURG_xxx เข้าโมเดล) — ตัวเลข AI จึงเท่า production

    🎓 เคสแรกของแต่ละห้องเรียงเฟสตาม workflow ไว้สอนผู้ใช้:
    OR2 รอผ่าตัด(ฉุกเฉิน+นาฬิการอ) → OR3 กำลังผ่า(เขียว) → OR4 ใกล้ครบ(ส้ม)
    → OR5 เกินเวลา(แดง) → OR6 ห้องรับ-ส่ง → OR7 พักฟื้น → OR8 จำหน่าย(เทา)
    เคสถัดไปของทุกห้อง = ยังไม่มา/รอผ่าตัด (มีปุ่ม "รับเข้า" ให้กดเล่นครบ flow)
    ทุกเคส _demo=True → ไม่เขียน DB วิจัย/สถิติจริงเด็ดขาด"""
    from datetime import timedelta
    now = _now()
    try:
        from demo_cases_data import DEMO_POOL
    except ImportError:
        print("[demo] ไม่พบ demo_cases_data.py — โหมดสาธิตว่าง")
        return []
    try:
        from main_or_core import predict_surgical_time as _pst
    except ImportError:
        _pst = None

    # เฟสสอนของ "เคสแรก" แต่ละห้อง (ห้องอื่น ๆ ของเคสถัดไป = ยังไม่มา)
    _PHASE = {91: 'wait', 92: 'run_ok', 93: 'run_near', 94: 'run_over',
              95: 'post_hold', 96: 'post_rec', 97: 'done'}
    cases = []
    for d in DEMO_POOL:
        # 🔮 ทำนายด้วยโซ่โมเดลจริง — surgeon ส่งเป็น SURG_xxx (TE ตรงตัวจริง)
        pred, rng, conf, pn = 60, None, 'ต่ำ', 0
        psrc = 'default'   # 🧭 ชั้นที่ให้คำทำนาย (ทำนายไม่ได้ = ค่าเริ่มต้น 60 นาที)
        if _pst is not None:
            try:
                _r = _pst(d['procedure'], d['age'],
                          surgeon=d.get('surgeon_code') or d['surgeon'],
                          division=d.get('division') or '1',
                          orroom=d['room'],
                          diagnosis=d.get('diagnosis') or '',
                          ward=d.get('ward') or '',
                          asa=d.get('ASA'), bmi=d.get('BMI'),
                          planicu=d.get('planicu'), blood=d.get('blood'),
                          or_room=d['room'], sched_hm=(d['sched_h'], d['sched_m']))
                pred = int(_r.get('predicted_min') or 60)
                rng = _r.get('predicted_range')
                conf = _r.get('confidence', 'ปานกลาง')
                pn = int(_r.get('proc_n') or 0)
                psrc = _r.get('source') or 'default'
            except Exception as _px:
                print(f"[demo] ทำนายไม่ได้ ใช้ 60 นาที: {_px}")
        _emg = d.get('optype', 'Elective') != 'Elective'
        from fam_code import gen_fam_code
        _demo_seed = f"{d['hn']}|{d['room']}|{d['ororder']}"
        # 🔑 15 พ.ย. 2026 (มุกกี้สั่ง): เคสสาธิตมีรหัสเคสเหมือนเคสจริง (เดิมไม่มี id เลย)
        #    → ใช้เส้นทางเดียวกับระบบจริงครบ: merge ราย-เคส, คีย์ปุ่มผูกรหัสเคส,
        #    และ log วิจัยโหมดซ้อม (log_case_state ข้ามเคสที่ไม่มี id)
        #    รหัสคงที่ต่อเคส (จาก seed เดียวกับ fam_code) เครื่องไหนสร้างก็ได้ตัวเดียวกัน
        import hashlib as _hl_demo
        c = {'id': 'DEMO_' + _hl_demo.md5(_demo_seed.encode('utf-8')).hexdigest()[:10],
             'status': 'not_arrived', 'ororder': d['ororder'],
             'fam_code': gen_fam_code(_demo_seed),
             'sched_hour': d['sched_h'], 'sched_min': d['sched_m'],
             'name': d['name'], 'hn': d['hn'], 'age': d['age'],
             'procedure': d['procedure'], 'diagnosis': d.get('diagnosis') or d['procedure'],
             'surgeon': d['surgeon'],          # 🎭 ชื่อ mask — โชว์บนบอร์ด
             'division': d.get('division') or '1', 'room': d['room'],
             'ward': d.get('ward') or '',
             'predicted_min': pred, 'effective_min': pred,
             'ai_predicted_min': pred, 'predicted_range': rng,
             'range_method': ('conformal' if rng else None),
             'proc_n': pn, 'confidence': conf, 'pred_source': psrc,
             'is_tf': False, '_demo': True,
             'is_emergency': _emg,
             'case_type': d.get('optype', 'Elective') if _emg else 'Elective'}
        for _k in ('ASA', 'BMI', 'planicu', 'blood'):   # 💉 preop (โชว์/ส่ง shadow)
            if d.get(_k) is not None:
                c[_k] = d[_k]

        # 🎬 จัดสถานะ: เคสแรกของห้อง = เฟสสอน · เคสถัดไป = ยังไม่มา (กดเล่นเอง)
        ph = _PHASE.get(d['room']) if d['ororder'] == 1 else None
        if ph == 'wait':                      # รอผ่าตัด (91 = เคสฉุกเฉินจริง → ไฟแดง)
            c['status'] = 'holding_pre'
            c['time_arrived_holding'] = now - timedelta(minutes=12)
        elif ph == 'run_ok':                  # กำลังผ่า เหลือเวลาเยอะ (เขียว)
            c['status'] = 'in_or'
            c['time_entered_or'] = now - timedelta(minutes=max(5, int(pred * 0.4)))
            # 🔄 20 พ.ย. 2026 (มุกกี้สั่ง): ให้การ์ด Turnover ของชุดสาธิตมีค่าตั้งแต่เปิด โดยไม่เปลี่ยนหน้าตาบอร์ด
            #    จำลองว่าห้องนี้มีเคสก่อนหน้าออกไป 15 นาทีก่อนเคสนี้เข้าห้อง (ค่าสมมติ ใช้เฉพาะเคส _demo
            #    อ่านที่ live_link.kpi_from_session) · ย้อนเคสนี้ออกจากห้อง = ค่านี้ไม่ถูกนับ
            c['_demo_turnover_min'] = 15
        elif ph == 'run_near':                # ใกล้ครบเวลา ~3 นาที (ส้ม mm:ss)
            c['status'] = 'in_or'
            c['time_entered_or'] = now - timedelta(minutes=max(1, pred - 3))
        elif ph == 'run_over':                # เกิน 1.5 เท่า (แดง + แจ้งเตือนหน้าบริหาร)
            c['status'] = 'in_or'
            c['time_entered_or'] = now - timedelta(minutes=int(pred * 1.5) + 8)
        elif ph == 'post_hold':               # ผ่าเสร็จ → ห้องรับ-ส่ง (ปุ่ม "จำหน่าย")
            act = pred + 9
            c.update(status='holding_post', actual_duration_min=act,
                     time_exited_or=now - timedelta(minutes=25),
                     time_entered_or=now - timedelta(minutes=25 + act))
        elif ph == 'post_rec':                # ผ่าเสร็จ → ห้องพักฟื้น (อีกปลายทาง)
            act = max(10, pred - 6)
            c.update(status='recovery', actual_duration_min=act,
                     time_exited_or=now - timedelta(minutes=35),
                     time_entered_or=now - timedelta(minutes=35 + act))
        elif ph == 'done':                    # จำหน่ายแล้ว (แถบเทา — จบ flow)
            act = pred + 4
            c.update(status='discharged', actual_duration_min=act,
                     time_discharged=now - timedelta(minutes=10),
                     time_exited_or=now - timedelta(minutes=95),
                     time_entered_or=now - timedelta(minutes=95 + act))
        # 🎬 เคสสอนเวลารอ (มุคกี้ปรับ 3 ส.ค. 2026):
        #    ทดสอบ4 (92#2) รอ 40 นาที = ใกล้เกณฑ์ · ทดสอบ5 (92#3) รอ 72 นาที
        #    = เกิน 60 → เห็นทั้งแจ้งเตือนรอนาน + ลอยขึ้นบนสุดของบอร์ด
        if d['room'] == 92 and d['ororder'] == 2:
            c['status'] = 'holding_pre'
            c['time_arrived_holding'] = now - timedelta(minutes=40)
        elif d['room'] == 92 and d['ororder'] == 3:
            c['status'] = 'holding_pre'
            c['time_arrived_holding'] = now - timedelta(minutes=72)
        # 🕓 เคส TF — to follow (มุคกี้สั่ง 4 ส.ค. 2026): เพื่อความสมจริงของบอร์ด
        #    OR4#3 กับ OR8#2 ไม่ระบุเวลานัด → ป้าย "นัด" ขึ้น TF และ placeholder
        #    23:55 ดันเคสไปท้ายคิวของห้องตัวเองอัตโนมัติ (กลไกเดียวกับ production)
        if (d['room'], d['ororder']) in ((93, 3), (97, 2)):
            c['is_tf'] = True
            c['sched_hour'], c['sched_min'] = 23, 55
        cases.append(c)
    return cases


_CUT_MIN = 15 * 60 + 30   # 15:30 = นาทีจากเที่ยงคืน


def _sched_min(c):
    h = c.get('sched_hour')
    return (h * 60 + (c.get('sched_min', 0) or 0)) if h is not None else None


def _case_end_min(c):
    """เวลาที่เคส 'จบ' (นาที) — ใช้เวลาจริงถ้ามี ไม่งั้นประเมินจาก sched + predicted
    เคส TF (ไม่ระบุเวลา — sched เป็น placeholder 23:55): ประเมินจากเวลาเข้าห้องจริง
    ถ้ายังไม่เข้าห้องถือว่ายังไม่รู้ → คืน 0 (ไม่นับเป็นรับเวรล่วงหน้า)"""
    for k in ('time_discharged', 'time_exited_or'):
        ts = c.get(k)
        if ts is not None and hasattr(ts, 'hour'):
            return ts.hour * 60 + ts.minute
    pred = int(c.get('effective_min') or c.get('predicted_min') or 60)
    if c.get('is_tf'):
        ent = c.get('time_entered_or')
        if ent is not None and hasattr(ent, 'hour'):
            return min(ent.hour * 60 + ent.minute + pred, 23 * 60 + 59)
        return 0  # TF ที่ยังไม่เริ่ม — เวลาไม่รู้จริง อย่าใช้ placeholder 23:55
    sh = c.get('sched_hour', 8) or 8
    sm = c.get('sched_min', 0) or 0
    return min(sh * 60 + sm + pred, 23 * 60 + 59)


def case_shift_class(c):
    """จัดประเภทเคส → 'นอกเวลา' / 'รับเวร' / 'ในเวลา' (3 กลุ่มไม่ทับกัน)
    - นอกเวลา: procnote ระบุ 'นอกเวลา' หรือ เวลานัดจริง >= 15:30
                (เคส TF ไม่นับ — 23:55 เป็นแค่ placeholder เรียงท้ายคิว)
    - รับเวร : ไม่ใช่นอกเวลา + ยังไม่เสร็จ/จบหลัง 15:30
    - ในเวลา : ที่เหลือ
    """
    sm = _sched_min(c)
    if c.get('is_after_note') or (not c.get('is_tf')
                                  and sm is not None and sm >= _CUT_MIN):
        return 'นอกเวลา'
    if _case_end_min(c) >= _CUT_MIN:
        return 'รับเวร'
    return 'ในเวลา'


# 🔐 PIN ปลดล็อกอัปโหลด CSV (เฉพาะผู้ดูแล) — อ่านจาก st.secrets['admin_pin']
# (เดิม hardcode ในโค้ด = ใครอ่านซอร์สบน GitHub ก็ปลดล็อกได้ — ย้ายเข้า secrets แล้ว)
from main_or_db import get_admin_pin as _get_admin_pin


def _enabled_room_options():
    """คืน [(room_no, ชื่อห้อง)] เฉพาะห้องที่เปิดใช้ (ไม่ถูกปิดในหน้าตั้งค่า)
    — ชื่อล้วน ไม่มีรหัสห้อง · ห้องที่ไม่มีใน settings = ถือว่าเปิด (default)"""
    from room_config import NEW_BUILDING_ROOMS, room_label
    try:
        from main_or_db import load_room_settings
        settings = load_room_settings()
    except Exception:
        settings = {}
    opts = []
    for r in NEW_BUILDING_ROOMS:
        s = settings.get(r)
        if s is None or s.get('enabled', True):
            opts.append((r, room_label(r)))
    return opts or [(r, room_label(r)) for r in NEW_BUILDING_ROOMS]

# สาขา (code → ชื่อ) สำหรับ dropdown ฟอร์มเพิ่มเคส — ตรงกับ DIV_CODE_MAP
_DIV_OPTIONS = [
    ('1', 'ศัลยกรรมทั่วไป'), ('2', 'ศัลยกรรมประสาทและสมอง'),
    ('3', 'ศัลยกรรมหู คอ จมูก'), ('4', 'ศัลยกรรมตกแต่ง'),
    ('5', 'ศัลยกรรมระบบทางเดินปัสสาวะ'), ('6', 'ศัลยกรรมลำไส้ใหญ่และทวารหนัก'),
    ('7', 'ศัลยกรรมหลอดเลือด'), ('8', 'ศัลยกรรมทรวงอก'),
    ('9', 'ศัลยกรรมตับ ตับอ่อน ทางเดินน้ำดี'), ('10', 'ปลูกถ่ายอวัยวะ'),
    ('41', 'ศัลยกรรมโรคหัวใจ'), ('71', 'ศัลยกรรมเด็ก'),
]


@st.cache_data(ttl=3600, show_spinner=False)
def _demo_surgeons_by_specialty():
    """🎭 รายชื่อแพทย์สำหรับช่อง "แพทย์ผ่าตัด" บนแอปสาธิต — ชื่อสมมุติล้วน
    ═══════════════════════════════════════════════════════════════════
    ⛔ PDPA (มุคกี้พบ 12 ส.ค. 2026): เดิม dropdown นี้ดึง DISTINCT surgeon_name
       จากตาราง cases ซึ่งบนแอปสาธิตคือ schema demo ที่มีชื่อแพทย์จริงปนอยู่
       → ชื่อบุคลากรจริงโผล่ให้ผู้ทรงคุณวุฒิ/คนนอกเห็น ทั้งที่กติกาข้อ 6 ของ
       โปรเจกต์ระบุว่าคนนอกได้สิทธิ์ DEMO เท่านั้น แอปนี้จึงห้ามมีชื่อจริงทุกกรณี

    ชุดนี้เอาจาก demo_cases_data.DEMO_POOL ซึ่งเป็นชื่อสมมุติที่จับคู่กับ SURG_xxx
    อยู่แล้ว (เช่น "แพทย์ C" = SURG_003) เคสที่ผู้ทรงพิมพ์เพิ่มเองจึงยังทำนายด้วย
    โมเดลจริงได้เหมือนเดิม · อ่านไม่ได้ = คืนว่าง (ช่องกลายเป็นพิมพ์อิสระ ไม่พัง
    และไม่มีทางหลุดชื่อจริง)"""
    try:
        from demo_cases_data import DEMO_POOL
        from main_or_db import div_name
    except Exception as _ex:
        print(f"[demo] อ่านรายชื่อแพทย์สาธิตไม่ได้ ({type(_ex).__name__}): {_ex}")
        return {}
    out = {}
    for _d in DEMO_POOL:
        _nm = str(_d.get('surgeon') or '').strip()
        if _nm:
            out.setdefault(div_name(str(_d.get('division') or '1')), set()).add(_nm)
    return {k: sorted(v) for k, v in out.items()}


def _surgeons_by_specialty():
    """🧑‍⚕️ {ชื่อสาขา: [ชื่อแพทย์]} จากประวัติในตาราง cases — เติม dropdown
    "แพทย์ผ่าตัด" ตามสาขาที่เลือก · unmask รหัส SURG_xxx ได้เมื่อเครื่องมีกุญแจ
    (เครื่องที่ไม่มีกุญแจ เช่น cloud → รายชื่อว่าง = ช่องกลายเป็นพิมพ์อิสระ ไม่พัง)
    key ด้วย "ชื่อสาขา" (div_name) — ครอบทั้งรหัสสาขาชุดเก่า (75,74,…) และใหม่ (1-10)
    🎭 แอปสาธิต: ตัดออกตั้งแต่บรรทัดแรก ไม่แตะตาราง cases เลย (PDPA — ห้ามชื่อจริง
       โผล่ให้คนนอกเห็น · ดู _demo_surgeons_by_specialty)"""
    try:
        if str(st.secrets.get('instance_mode', '')).lower() == 'demo':
            return _demo_surgeons_by_specialty()
    except Exception:
        pass
    try:
        from main_or_db import get_conn, div_name
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT DISTINCT division_code, surgeon_name FROM cases "
                "WHERE surgeon_name IS NOT NULL AND surgeon_name <> ''").fetchall()
        finally:
            conn.close()
    except Exception:
        return {}
    try:
        from staff_unmask import unmask
    except Exception:
        def unmask(x):
            return x

    import re as _re
    _thai = _re.compile(r'[ก-๙]')

    # 🛡️ ชั้นที่ 1: whitelist จากทะเบียนแพทย์ (staff_mapping.csv — เครื่องที่มีกุญแจ)
    #    กันข้อมูล "กรอกผิดช่อง" ในตาราง cases (เช่นชื่อวินิจฉัย/หัตถการหลุดมา
    #    อยู่คอลัมน์แพทย์: 'C spondylosis', 'Sequelae of stroke') — เจอจริง 4 ก.ค. 2026
    _wl = set()
    try:
        import csv as _csv
        _mp = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                            'staff_mapping.csv')
        with open(_mp, encoding='utf-8-sig') as _f:
            for _r in _csv.DictReader(_f):
                if str(_r.get('role', '')).strip() == 'surgeon':
                    _nm = _re.sub(r'\s+', ' ',
                                  str(_r.get('original_name', '')).strip())
                    if _nm:
                        _wl.add(_nm)
    except Exception:
        pass    # ไม่มีไฟล์ (เช่นบน cloud) → ใช้ heuristic ชั้นที่ 2 แทน

    out = {}
    for _dv, _nm in rows:
        _nm2 = _re.sub(r'\s+', ' ', str(unmask(str(_nm))).strip())
        if not _nm2 or _nm2.upper().startswith(('SURG_', 'SCRUB_', 'CIRC_')):
            continue    # ยังเป็นรหัส mask (ไม่มีกุญแจบนเครื่องนี้) — ไม่โชว์รหัสให้ผู้ใช้
        if _nm2.lower() == 'resident':
            continue    # 🧑‍⚕️ dropdown = แพทย์ staff เท่านั้น (มุคกี้กำหนด 4 ก.ค. 2026)
            # เคส resident: พยาบาลพิมพ์ชื่อเองในช่องได้ (accept_new_options)
        if _wl:
            if _nm2 not in _wl:
                continue    # ไม่อยู่ในทะเบียนแพทย์ = ขยะกรอกผิดช่อง — ตัดทิ้ง
        else:
            # 🛡️ ชั้นที่ 2 (ไม่มีทะเบียน): ชื่อแพทย์ไทยต้องมีอักษรไทย ไม่มีตัวเลข
            #    และยาวพอเหมาะ — ตัดชื่อโรค/หัตถการภาษาอังกฤษที่ปนมา
            if (not _thai.search(_nm2) or any(ch.isdigit() for ch in _nm2)
                    or len(_nm2) > 45):
                continue
        out.setdefault(div_name(_dv), set()).add(_nm2)
    return {k: sorted(v) for k, v in out.items()}


def _render_add_case_form(demo_active):
    """ฟอร์มเพิ่มเคส walk-in/แทรก — กรอกเฉพาะข้อมูลที่โมเดลใช้ แล้วทำนายเวลา เข้าบอร์ด"""
    import uuid
    # 🖥️ 2 ส.ค. 2026 (มุคกี้สั่ง): แอป DEMO เปิด Manual ได้แม้สวิตช์ 🎬 เปิดอยู่ —
    #    ผู้ทรงพิมพ์เคสแทรกเข้าบอร์ดสาธิตเองได้ (จำลองสถานการณ์ walk-in)
    try:
        _demo_inst = str(st.secrets.get('instance_mode', '')).lower() == 'demo'
    except Exception:
        _demo_inst = False
    if demo_active and not _demo_inst:
        st.caption("ℹ️ ปิดสวิตช์ 🎬 สาธิต ด้านบนก่อน เพื่อเพิ่มเคสจริง")
        return
    if demo_active and _demo_inst:
        st.caption("🖥️ เพิ่มเคสจำลองแทรกเข้าบอร์ดสาธิตได้เลย — "
                   "ลองสถานการณ์เคส walk-in/เคสแทรก ระบบทำนายเวลาด้วย AI จริง")
    _room_opts = _enabled_room_options()  # เฉพาะห้องที่เปิดใช้ · ชื่อล้วน
    st.caption("กรอกเฉพาะข้อมูลที่จำเป็น — ช่องที่มี 🤖 คือข้อมูลที่ AI ใช้ทำนายเวลา "
               "(ระบบจับคู่ชื่อหัตถการ/แพทย์ใกล้เคียงให้อัตโนมัติ)")

    c1, c2 = st.columns(2)
    name = c1.text_input("ชื่อ-สกุล", key="ac_name", placeholder="ชื่อผู้ป่วย")
    age = c2.number_input("🤖 อายุ (ปี)", min_value=0, max_value=120, value=50,
                          step=1, key="ac_age")
    proc = st.text_input("🤖 หัตถการ (ICD-9) *", key="ac_proc",
                         placeholder="เช่น Laparoscopic cholecystectomy")
    diag = st.text_input("🤖 วินิจฉัย (ICD-10)", key="ac_diag",
                         placeholder="เช่น Cholelithiasis")
    # 🧑‍⚕️ ลำดับใหม่ (4 ก.ค. 2026): เลือก "สาขา" ก่อน → ช่องแพทย์กรองรายชื่อตามสาขา
    #    แต่ยังพิมพ์ชื่อใหม่ได้ (แพทย์ที่ไม่เคยมีในระบบ) · บังคับกรอกเพราะโมเดลใช้
    #    แพทย์ (~24%) + หัตถการ (~30%) เป็น feature หลัก
    c3, c4 = st.columns(2)
    _div_label = c3.selectbox("🤖 สาขา (เลือกก่อน — ใช้กรองรายชื่อแพทย์)",
                              [d[1] for d in _DIV_OPTIONS], key="ac_div")
    _div_code = next((d[0] for d in _DIV_OPTIONS if d[1] == _div_label), '75')
    _known_surg = _surgeons_by_specialty().get(_div_label, [])
    with c4:
        try:
            # Streamlit ≥1.45: selectbox พิมพ์ค้นหาได้ + accept_new_options
            surg = st.selectbox(
                "🤖 แพทย์ผ่าตัด *", options=_known_surg, index=None,
                key="ac_surg_sel", accept_new_options=True,
                placeholder="พิมพ์ค้นหา หรือพิมพ์ชื่อแพทย์ใหม่แล้วกด Enter",
                help=((f"รายชื่อแพทย์สมมุติของระบบสาธิต ({len(_known_surg)} คน) : "
                       "พิมพ์ชื่ออื่นเองก็ได้ ระบบทำนายเวลาให้เหมือนกัน")
                      if _demo_inst else
                      (f"รายชื่อจากประวัติเคสสาขานี้ ({len(_known_surg)} คน) — "
                       "ถ้าเป็นแพทย์ใหม่ พิมพ์ชื่อ-สกุลเต็มแล้วกด Enter ได้เลย")))
        except TypeError:   # streamlit เก่ากว่า 1.45 — พิมพ์อิสระตามเดิม
            surg = st.text_input("🤖 แพทย์ผ่าตัด *", key="ac_surg",
                                 placeholder="ชื่อแพทย์")
    surg = (surg or '').strip()
    c5, c6 = st.columns(2)
    _room_label = c5.selectbox("🤖 ห้อง", [lbl for _, lbl in _room_opts],
                               key="ac_room")
    from datetime import time as _time
    _sched = c6.time_input("🤖 เวลานัด", value=_time(9, 0), key="ac_time")
    # 💉 feature จาก preop (19 ก.ค. 2026) — จอง ICU 8.5% · จองเลือด 8.0% · ASA 5.9%
    #    ของ feature importance รวม — ไม่รู้ก็ข้ามได้ (โมเดลใช้ค่ากลางแทน)
    cp1, cp2, cp3 = st.columns(3)
    _asa = cp1.selectbox("🤖 ASA", ['ไม่ระบุ', '1', '2', '3', '4', '5',
                                    '1E', '2E', '3E', '4E', '5E'],
                         key="ac_asa", help="จากใบประเมิน preop วิสัญญี — ถ้ามี")
    _blood = cp2.selectbox("🤖 จองเลือด", ['ไม่ระบุ', 'จอง', 'ไม่จอง'],
                           key="ac_blood")
    _icu = cp3.selectbox("🤖 จอง ICU", ['ไม่ระบุ', 'จอง', 'ไม่จอง'],
                         key="ac_icu")
    ce1, ce2 = st.columns(2)
    _no_time = ce1.checkbox("ไม่ระบุเวลา (เคส TF — เรียงท้ายคิว)", key="ac_tf")
    is_emer = ce2.checkbox("🔴 เคสฉุกเฉิน (ติดไฟแดงบนบอร์ด)", key="ac_emer")
    if _no_time:
        _sched = None

    cbtn1, cbtn2 = st.columns([3, 1])
    if cbtn1.button("🤖 เพิ่มเคส + ทำนายเวลา", type="primary", width='stretch',
                    key="ac_submit"):
        if not (proc or '').strip() or not surg:
            st.error("กรุณากรอก 'หัตถการ' และ 'แพทย์ผ่าตัด' ให้ครบ — "
                     "AI ใช้สองช่องนี้เป็นข้อมูลหลักในการทำนายเวลา")
            return
        _room_no = next((rn for rn, lbl in _room_opts if lbl == _room_label),
                        _room_opts[0][0])
        if _sched is not None:
            sched_h, sched_m, is_tf = _sched.hour, _sched.minute, False
        else:
            sched_h, sched_m, is_tf = 23, 55, True  # ไม่ระบุเวลา = TF (เรียงท้าย)
        # แปลงค่าฟอร์ม preop → รูปแบบที่โมเดลใช้ ('ไม่ระบุ' = ไม่ส่ง)
        _asa_v = _asa if _asa != 'ไม่ระบุ' else None
        _blood_v = {'จอง': 'มี', 'ไม่จอง': 'ไม่มี'}.get(_blood)
        _icu_v = {'จอง': 'มี', 'ไม่จอง': 'ไม่มี'}.get(_icu)
        try:
            from preop_merge import sex_from_name as _sfn
            _sex_v = _sfn(name)
        except Exception:
            _sex_v = None
        # ทำนายเวลาด้วยโมเดล (ส่งข้อมูลครบที่กรอก)
        try:
            from main_or_core import predict_surgical_time
            _pred = predict_surgical_time(
                procedure=proc.strip().upper(), age=int(age),
                surgeon=(surg or '').strip(), division=str(_div_code),
                op_hour=sched_h if sched_h < 23 else 9,
                op_date=_now(), orroom=int(_room_no),
                diagnosis=(diag or '').strip(),
                asa=_asa_v, blood=_blood_v, planicu=_icu_v, sex=_sex_v,
                or_room=int(_room_no), sched_hm=(sched_h, sched_m))
            _pm = int(_pred.get('predicted_min') or 60)
            _conf = _pred.get('confidence')
            _pn = _pred.get('proc_n', 0)
            _rng = _pred.get('predicted_range')
            _rngm = _pred.get('range_method')
            _psrc = _pred.get('source') or 'default'   # 🧭 ชั้นที่ให้คำทำนาย
        except Exception as _ex:
            print(f"[add_case] predict ล้มเหลว: {_ex}")
            _pm, _conf, _pn, _rng, _rngm = 60, 'ต่ำ', 0, None, None
            _psrc = 'default'
        from fam_code import gen_fam_code
        _manual_id = f"MANUAL_{uuid.uuid4().hex[:8]}"
        case = {
            'id': _manual_id, 'fam_code': gen_fam_code(_manual_id),
            'hn': '', 'name': (name or '').strip() or 'ไม่ระบุ',
            'age': int(age), 'diagnosis': (diag or '').strip() or '-',
            'procedure': proc.strip().upper(), 'anesthesia': '-',
            'surgeon': (surg or '').strip(), 'room': _room_no,
            'division': str(_div_code), 'ororder': 99,
            'case_type': 'Emergency' if is_emer else 'Elective',
            'is_emergency': is_emer, 'ward': '',
            'sched_date': _now().date(), 'sched_hour': sched_h,
            'sched_min': sched_m, 'is_tf': is_tf, 'is_after_note': False,
            'procnote': '', 'predicted_min': _pm, 'confidence': _conf,
            'proc_n': _pn, 'pred_source': _psrc,
            'predicted_range': _rng, 'range_method': _rngm,   # 📏 ช่วง conformal 90%
            'status': 'not_arrived', 'ai_predicted_min': _pm,
            'user_override_min': None, 'effective_min': _pm,
            'or_room_assigned': _room_no,
            'time_arrived_holding': None, 'time_entered_or': None,
            'time_exited_or': None, 'time_discharged': None,
            'actual_duration_min': None,
            # 💉 เก็บ feature preop ติดเคสไว้ — shadow log ใช้ชุดเดียวกับบอร์ด
            'ASA': _asa_v, 'blood': _blood_v, 'planicu': _icu_v, 'sex': _sex_v,
        }
        _cur = list(st.session_state.patient_cases)
        _cur.append(case)
        st.session_state.patient_cases = _cur
        # 🖥️ แอป DEMO ขณะสาธิต: คงธงสาธิตไว้ — ถ้าปิดธง toggle จะโหลดชุดจำลอง
        #    ใหม่ทับเคสที่เพิ่งพิมพ์เพิ่ม (บั๊กแฝงเดิม) · production พฤติกรรมเดิม
        if not (_demo_inst and demo_active):
            st.session_state['_or_demo'] = False
        _mark_board_dirty(case)   # CR-2: เพิ่มเคสใหม่ → ดันขึ้นบอร์ดกลาง
        _rng_txt = (f" · ช่วง 90%: {int(_rng[0])}–{int(_rng[1])} นาที"
                    if (_rngm == 'conformal' and _rng) else "")
        from main_or_db import mask_patient_name as _mpn
        st.success(f"✅ เพิ่มเคส '{_mpn(case['name'])}' แล้ว — AI ทำนาย {_pm} นาที "
                   f"(จาก {_pn} เคส){_rng_txt}")
        _rerun_board()
    if cbtn2.button("ล้างฟอร์ม", key="ac_clear", width='stretch'):
        for _k in ('ac_name', 'ac_proc', 'ac_diag', 'ac_surg', 'ac_surg_sel'):
            st.session_state.pop(_k, None)
        _rerun_board()


# ➕ 26 พ.ย. 2026 (มุกกี้สั่ง): เพิ่มเคสทีละรายจากหน้าบอร์ด (ปุ่มอยู่หน้าช่องค้นหา)
#    พิมพ์เฉพาะที่จำเป็น 4 ช่อง : ห้อง ชื่อ หัตถการ แพทย์ · ที่เหลือพับไว้ ไม่บังคับ
#    สาขาไม่ต้องเลือก : อนุมานจากแพทย์ที่เลือก ถ้าไม่รู้จักใช้สาขาประจำห้อง
#    (ฟอร์มเต็ม _render_add_case_form ในปุ่ม ⋯ ยังอยู่ สำหรับคนที่อยากกรอก ASA/เลือด/ICU)
_SPEC_TO_DIV = {'GEN': '1', 'NEURO': '2', 'ENT': '3', 'PLASTIC': '4', 'URO': '5',
                'VAS': '7', 'GEN&ENT': '1', 'EM': '1', 'SCOPE': '1'}


def render_quick_add_form(default_room_label=None):
    """ฟอร์มเพิ่มเคสแบบย่อ · เรียกจาก tracking_board (ใน popover หน้าช่องค้นหา)"""
    import uuid
    from datetime import time as _time
    try:
        _demo_inst = str(st.secrets.get('instance_mode', '')).lower() == 'demo'
    except Exception:
        _demo_inst = False
    _demo_active = bool(st.session_state.get('_or_demo'))
    if _demo_active and not _demo_inst:
        st.caption("ปิดสวิตช์สาธิตด้านบนก่อน เพื่อเพิ่มเคสจริง")
        return
    _room_opts = _enabled_room_options()
    _labels = [lbl for _, lbl in _room_opts]
    _ri = _labels.index(default_room_label) if default_room_label in _labels else 0
    st.markdown("**เพิ่มเคส 1 ราย**")
    _room_label = st.selectbox("ห้อง", _labels, index=_ri, key="qa_room")
    _room_no = next((rn for rn, lbl in _room_opts if lbl == _room_label), _room_opts[0][0])
    name = st.text_input("ชื่อผู้ป่วย", key="qa_name", placeholder="ชื่อ นามสกุล")
    proc = st.text_input("หัตถการ", key="qa_proc", placeholder="เช่น Appendectomy")
    # 🧑‍⚕️ รายชื่อแพทย์ : สาขาประจำห้องขึ้นก่อน ตามด้วยสาขาอื่น · พิมพ์ชื่อใหม่ได้
    try:
        from room_config import ROOM_INFO as _RI
        _room_div = _SPEC_TO_DIV.get(_RI.get(int(_room_no), ('', ''))[1], '1')
    except Exception:
        _room_div = '1'
    _by_div = _surgeons_by_specialty() or {}
    _room_div_name = next((d[1] for d in _DIV_OPTIONS if d[0] == _room_div), '')
    _surg_opts = list(_by_div.get(_room_div_name, []))
    for _dn, _lst in _by_div.items():
        _surg_opts += [x for x in _lst if x not in _surg_opts]
    try:
        surg = st.selectbox("แพทย์ผ่าตัด", options=_surg_opts, index=None, key="qa_surg",
                            accept_new_options=True,
                            placeholder="พิมพ์ค้นหา หรือพิมพ์ชื่อใหม่แล้วกด Enter")
    except TypeError:
        surg = st.text_input("แพทย์ผ่าตัด", key="qa_surg_txt", placeholder="ชื่อแพทย์")
    surg = (surg or '').strip()
    is_emer = st.checkbox("เคสฉุกเฉิน", key="qa_emer")
    with st.expander("ใส่เพิ่ม (ไม่บังคับ) : HN เวลานัด อายุ"):
        hn = st.text_input("HN", key="qa_hn")
        _has_time = st.checkbox("ระบุเวลานัด (ไม่ระบุ = ต่อท้ายคิวของห้อง)", key="qa_has_time")
        _sched = st.time_input("เวลานัด", value=_time(9, 0), key="qa_time",
                               disabled=not _has_time)
        age = st.number_input("อายุ (ปี)", min_value=0, max_value=120, value=None, step=1,
                              key="qa_age", placeholder="ไม่ทราบ")   # 🎂 1 ธ.ค. 2026: ว่าง = แบบจำลองเติมค่ากลางเอง
    if not st.button("เพิ่มเคส", type="primary", width='stretch', key="qa_submit"):
        return
    if not (name or '').strip() or not (proc or '').strip() or not surg:
        st.error("กรอก ชื่อผู้ป่วย หัตถการ และแพทย์ผ่าตัด ให้ครบก่อน")
        return
    if _has_time:
        sched_h, sched_m, is_tf = _sched.hour, _sched.minute, False
    else:
        sched_h, sched_m, is_tf = 23, 55, True     # ไม่ระบุเวลา = เรียงท้ายคิว (แบบเคส TF)
    _div_code = next((c for c, n in _DIV_OPTIONS if surg in _by_div.get(n, [])), _room_div)
    try:
        from preop_merge import sex_from_name as _sfn
        _sex_v = _sfn(name)
    except Exception:
        _sex_v = None
    try:
        from main_or_core import predict_surgical_time
        _pred = predict_surgical_time(
            procedure=proc.strip().upper(), age=(int(age) if age is not None else None), surgeon=surg,
            division=str(_div_code), op_hour=sched_h if sched_h < 23 else 9,
            op_date=_now(), orroom=int(_room_no), diagnosis='',
            asa=None, blood=None, planicu=None, sex=_sex_v,
            or_room=int(_room_no), sched_hm=(sched_h, sched_m))
        _pm = int(_pred.get('predicted_min') or 60)
        _conf, _pn = _pred.get('confidence'), _pred.get('proc_n', 0)
        _rng, _rngm = _pred.get('predicted_range'), _pred.get('range_method')
        _psrc = _pred.get('source') or 'default'
    except Exception as _ex:
        print(f"[quick_add] predict ล้มเหลว: {_ex}")
        _pm, _conf, _pn, _rng, _rngm, _psrc = 60, 'ต่ำ', 0, None, None, 'default'
    from fam_code import gen_fam_code
    _manual_id = f"MANUAL_{uuid.uuid4().hex[:8]}"
    case = {
        'id': _manual_id, 'fam_code': gen_fam_code(_manual_id),
        'hn': (hn or '').strip(), 'name': name.strip(),
        'age': (int(age) if age is not None else None), 'diagnosis': '-',
        'procedure': proc.strip().upper(), 'anesthesia': '-',
        'surgeon': surg, 'room': _room_no,
        'division': str(_div_code), 'ororder': 99,
        'case_type': 'Emergency' if is_emer else 'Elective',
        'is_emergency': is_emer, 'ward': '',
        'sched_date': _now().date(), 'sched_hour': sched_h,
        'sched_min': sched_m, 'is_tf': is_tf, 'is_after_note': False,
        'procnote': '', 'predicted_min': _pm, 'confidence': _conf,
        'proc_n': _pn, 'pred_source': _psrc,
        'predicted_range': _rng, 'range_method': _rngm,
        'status': 'not_arrived', 'ai_predicted_min': _pm,
        'user_override_min': None, 'effective_min': _pm,
        'or_room_assigned': _room_no,
        'time_arrived_holding': None, 'time_entered_or': None,
        'time_exited_or': None, 'time_discharged': None,
        'actual_duration_min': None,
        'ASA': None, 'blood': None, 'planicu': None, 'sex': _sex_v,
    }
    st.session_state.patient_cases = list(st.session_state.patient_cases) + [case]
    if not (_demo_inst and _demo_active):
        st.session_state['_or_demo'] = False
    _mark_board_dirty(case)
    for _k in ('qa_name', 'qa_proc', 'qa_surg', 'qa_surg_txt', 'qa_hn', 'qa_emer', 'qa_has_time'):
        st.session_state.pop(_k, None)
    _toast_ok(f"เพิ่มเคสแล้ว : ทำนายใช้ห้อง {_pm} น.")
    _rerun_board()


def render_csv_upload(bare=False):
    """📤 อัปโหลดตารางผ่าตัด (CSV+preop) — อยู่บนหน้าตารางผ่าตัด เหนือ ➕ เพิ่มเคส
    🔓 19 ก.ค. 2026 (มุคกี้สั่ง): อัปโหลดเปิดให้พยาบาลทุกคน ไม่ต้องใส่ PIN —
    PIN ย้ายไปคุมเฉพาะ 🗑️ ล้างกระดาน (ลบได้เฉพาะผู้ดูแล)
    bare=True (5 ส.ค. 2026): วาดเนื้อในโดยไม่ห่อ expander — ใช้ในแท็บ 🧰 เครื่องมือ"""
    import contextlib
    _demo_active = bool(st.session_state.get('_or_demo'))
    _wrap = (contextlib.nullcontext() if bare else
             st.expander("📤 อัปโหลดตารางผ่าตัดวันนี้ (CSV/Excel)", expanded=False))
    with _wrap:
        # 🖥️ ข้อความนำต่างกันตาม instance (มุคกี้สั่ง 2 ส.ค. 2026)
        try:
            _demo_inst_up = str(st.secrets.get('instance_mode', '')).lower() == 'demo'
        except Exception:
            _demo_inst_up = False
        if _demo_inst_up:
            st.caption("🖥️ ระบบสาธิต: กดปุ่ม 🎬 เปิดโหมดสาธิต จะมีเคสจำลองพร้อมใช้งานทันที")
        else:
            # 📄 22 พ.ย. 2026 (มุกกี้แจ้ง): ไฟล์ .xls จาก HIS เสียตั้งแต่ต้นทาง ใช้ CSV เป็นหลัก
            #    ตัวอ่าน CSV แก้เรื่อง comma ทำคอลัมน์เลื่อนแล้ว จึงเลิกแนะนำ Excel
            st.caption("📅 งานประจำ: อัปโหลดตารางผ่าตัดจากไฟล์ CSV ของ HIS "
                       "(ของวันนี้ หรือของวันทำการถัดไปตอนเย็น)")
        if _demo_active:
            st.caption("ℹ️ กดปุ่ม ⏹️ ปิดโหมดสาธิต ด้านบนก่อน เพื่ออัปโหลดตารางจริง")
        # 📊 1 ส.ค. 2026: เปิดรับ Excel — แนะนำใช้ .xls/.xlsx จาก HIS แทน CSV
        #    (CSV ที่ HIS ไม่ครอบ quote เจอ comma ในช่องหัตถการแล้วคอลัมน์เลื่อน)
        _up = st.file_uploader("① ไฟล์ตารางผ่าตัดจาก HIS (.xls/.xlsx/.csv)",
                               type=["xls", "xlsx", "csv"],
                               key="orboard_csv", disabled=_demo_active,
                               help="ใช้ไฟล์ CSV ที่ส่งออกจาก HIS ได้ตรง ๆ ไม่ต้องเปิดแก้ใน Excel ก่อน : "
                                    "ชื่อหัตถการหรือวินิจฉัยที่มี comma อ่านได้ถูกช่อง")
        # 💉 ไฟล์ preop วิสัญญี (19 ก.ค. 2026) — เติม ASA/BMI/จองเลือด/จอง ICU
        #    ให้โมเดล (feature ที่บอร์ดไม่เคยมี) · ไม่ใส่ = ทำงานแบบเดิม
        _up_pre = st.file_uploader(
            "② ไฟล์ preop ของวิสัญญี (.xls/.csv)",
            type=["xls", "xlsx", "csv"], key="orboard_preop", disabled=_demo_active,
            help="ไฟล์ประเมินก่อนผ่าตัดจากวิสัญญี — ระบบจับคู่ผู้ป่วยด้วย HN "
                 "แล้วเติม ASA / BMI / จองเลือด / จอง ICU ให้ AI ใช้ทำนาย")
        _rep = st.checkbox("แทนที่เคส 'ยังไม่มา' เดิม (กันซ้ำ)", value=True,
                           key="orboard_rep", disabled=_demo_active)
        # 🗓️ 22 พ.ย. 2026 (มุกกี้สั่ง): อัปโหลดตารางของวันทำการถัดไปไว้ล่วงหน้าได้ (งานประจำ 16:00 น.)
        #    เก็บเป็นตารางที่เตรียมไว้ ไม่แตะบอร์ดวันนี้ · ถึงวันนั้นเครื่องแรกที่เปิดบอร์ดซึ่งยังว่างจะได้ตารางขึ้นเอง
        #    (กลไกเดิมของ tomorrow_plan.promote_plan_if_needed) · หลัง 15:00 น. ตั้งต้นที่วันทำการถัดไป
        try:
            from tomorrow_plan import _next_workday as _nwd, _th_date as _thd_up
            _d_today = _now().date()
            _d_next = _nwd(_d_today)
            _target = st.radio(
                "ตารางนี้เป็นของวันไหน",
                [f"วันนี้ ({_thd_up(_d_today)})", f"วันทำการถัดไป ({_thd_up(_d_next)})"],
                index=1 if _now().hour >= 15 else 0, horizontal=True,
                key="orboard_target", disabled=_demo_active)
            _ahead = _target.startswith("วันทำการถัดไป")
        except Exception as _tx:
            print(f"[upload] เลือกวันของตารางไม่ได้ ใช้วันนี้: {_tx}")
            _ahead, _d_next = False, None
        # 🧪 อัปโหลดเพื่อ "ทดสอบระบบ": ติดธง _demo ทุกเคส → กดได้ครบทุก flow
        #    แต่ override_log / shadow_v2_log / case_history จะไม่ถูกเขียนเลย
        #    (ไม่มีรอยใน DB วิจัย) · ทดสอบเสร็จกด 🗑️ ล้างกระดานวันนี้ = จบสะอาด
        # 🙈 26 พ.ย. 2026 (มุกกี้สั่ง): ติ๊กโหมดทดสอบเห็นเฉพาะรหัสผู้วิจัย · รหัสอื่น = อัปโหลดจริงเสมอ
        _testmode = st.session_state.get('role') == 'admin' and st.checkbox(
            "🧪 โหมดทดสอบระบบ : เคสชุดนี้จะไม่ถูกบันทึกลงฐานข้อมูลวิจัย",
            value=False, key="orboard_testmode", disabled=_demo_active,
            help="ติ๊กเมื่อใช้ไฟล์ทดสอบ: บอร์ดทำงานเหมือนจริงทุกอย่าง แต่ไม่เขียน "
                 "override/shadow/case_history · เสร็จแล้วลบทิ้งด้วยปุ่ม "
                 "'🗑️ ล้างกระดานวันนี้' ด้านล่าง")
        if _up is not None and not _demo_active and st.button(
                "✅ โหลดเข้าบอร์ด + ทำนายเวลา",
                type="primary", width='stretch', key="orboard_load"):
            with st.spinner("กำลังอ่านไฟล์ + ทำนายเวลา..."):
                try:
                    from main_or_app import parse_schedule_csv_to_cases
                    _new = parse_schedule_csv_to_cases(_up)
                except Exception as _ex:
                    _new = []
                    st.error(f"อ่านไฟล์ไม่สำเร็จ: {_ex}")
            if not _new:
                st.warning("ไม่พบเคสในไฟล์ — ลองตรวจหัวคอลัมน์ (hn/ชื่อ/หัตถการ/เวลา/ห้อง)")
            else:
                # 💉 เติมเพศจากคำนำหน้า + ข้อมูล preop วิสัญญี → ทำนายใหม่ครบ feature
                try:
                    from preop_merge import enrich_cases, load_preop
                    _pm = load_preop(_up_pre) if _up_pre is not None else None
                    _nm = enrich_cases(_new, _pm)
                    if _pm is not None:
                        st.info(f"💉 จับคู่ข้อมูลวิสัญญีได้ {_nm}/{len(_new)} เคส "
                                f"(จับคู่ด้วย HN — เคสที่ไม่เจอใช้ค่าทำนายแบบเดิม)")
                    from main_or_core import predict_surgical_time as _pst
                    for _ec in _new:
                        if not (_ec.get('ASA') or _ec.get('BMI') or _ec.get('sex')
                                or _ec.get('planicu') or _ec.get('blood')):
                            continue
                        _pr = _pst(
                            _ec['procedure'], _ec['age'], _ec['surgeon'],
                            _ec['division'],
                            _ec['sched_hour'] if _ec['sched_hour'] < 23 else 9,
                            diagnosis=(_ec.get('diagnosis')
                                       if _ec.get('diagnosis') != '-' else ''),
                            ward=_ec.get('ward') or '',
                            asa=_ec.get('ASA'), bmi=_ec.get('BMI'),
                            sex=_ec.get('sex'), planicu=_ec.get('planicu'),
                            blood=_ec.get('blood'),
                            or_room=_ec.get('room'),
                            sched_hm=(_ec['sched_hour'], _ec.get('sched_min') or 0))
                        _ec['predicted_min'] = _pr['predicted_min']
                        _ec['ai_predicted_min'] = _pr['predicted_min']
                        _ec['effective_min'] = _pr['predicted_min']
                        _ec['confidence'] = _pr['confidence']
                        _ec['proc_n'] = _pr.get('proc_n', 0)
                        _ec['pred_source'] = _pr.get('source')   # 🧭 ชั้นที่ให้คำทำนาย
                        _ec['predicted_range'] = _pr.get('predicted_range')
                except Exception as _px:
                    st.warning(f"เติมข้อมูล preop ไม่สำเร็จ (ใช้ค่าทำนายเดิม): {_px}")
                if _ahead:
                    # 🗓️ เก็บเป็นตารางของวันทำการถัดไป (mask ชื่อ/HN ก่อนเขียน เหมือนบอร์ดกลาง)
                    from tomorrow_plan import load_day_plan, save_day_plan, _mask_cases
                    if _testmode:
                        for _nc in _new:
                            _nc['_demo'] = True
                    _dkey = _d_next.isoformat()
                    _plan = load_day_plan(_dkey) or {}
                    _plan['cases'] = _mask_cases(_new)
                    _plan['uploaded_at'] = _now().strftime('%H:%M')
                    _plan['promoted'] = False
                    if save_day_plan(_dkey, _plan):
                        st.success(f"✅ เก็บตารางของ{_thd_up(_d_next)} แล้ว {len(_new)} เคส : "
                                   f"บอร์ดวันนี้ไม่เปลี่ยน ตารางนี้จะขึ้นบอร์ดเองเมื่อเปิดระบบในวันนั้น")
                    else:
                        st.error("บันทึกตารางล่วงหน้าไม่สำเร็จ : ลองอัปโหลดอีกครั้ง หรืออัปโหลดเป็นตารางของวันนี้ในเช้าวันนั้น")
                else:
                    _cur = list(st.session_state.patient_cases)
                    if _rep:
                        _cur = [c for c in _cur if c.get('status') != 'not_arrived']
                    _seen_hn = {c.get('hn') for c in _cur if c.get('hn')}
                    _added = 0
                    for _nc in _new:
                        if _nc.get('hn') and _nc['hn'] in _seen_hn:
                            continue
                        if _testmode:
                            _nc['_demo'] = True   # 🧪 เคสทดสอบ — guard ทุกจุดจะไม่เขียน DB วิจัย
                        _cur.append(_nc)
                        _added += 1
                    st.session_state.patient_cases = _cur
                    st.session_state['_or_demo'] = False
                    st.session_state['_board_dirty'] = True   # CR-2: โหลดตารางใหม่ → ดันขึ้นบอร์ดกลาง
                    # 💾 23 พ.ย. 2026 (มุกกี้สั่ง): อัปโหลดแล้วบันทึกลง Supabase ทันที
                    #    เดิมรอให้บอร์ดวาดรอบถัดไปค่อยเซฟ ถ้าอัปโหลดจากหน้าอื่นหรือปิดหน้าก่อน ตารางไม่ขึ้นบอร์ดกลาง
                    #    dirty_ids ว่าง = งานเป็นชุด ของเราชนะตอน merge (ดู _save_board_snapshot)
                    st.session_state['_board_dirty_ids'] = set()
                    if _save_board_snapshot(_cur):
                        st.session_state['_board_dirty'] = False
                        _synced = True
                    else:
                        _synced = False   # คง dirty ไว้ บอร์ดจะลองเซฟซ้ำเองรอบถัดไป
                    # 🌱 23 พ.ย. 2026 (มุกกี้สั่ง): อัปโหลดแล้วสร้างแถวข้อมูลวิจัยทันที (ค่าที่ AI ทำนาย)
                    #    เคสที่ไม่มีใครกดปุ่มจะได้มีแถวให้เติมเวลาจริงจาก intraop ภายหลัง
                    #    เคส 🧪 ทดสอบ (_demo) ถูกประตูวิจัยกันออกเอง · พังไม่กระทบบอร์ด
                    try:
                        from research_log import seed_cases as _seed_rl
                        _seed_rl(_cur)
                    except Exception as _sx:
                        print(f"[research_log] seed ตอนอัปโหลดไม่สำเร็จ (ข้าม): {_sx}")
                    _msg = f"✅ โหลด {_added} เคสเข้าบอร์ดแล้ว : ไปดูที่หน้า 📋 ตารางผ่าตัด"
                    if _testmode:
                        _msg += " · 🧪 โหมดทดสอบ (ไม่บันทึกลงฐานข้อมูลวิจัย)"
                    st.success(_msg)
                    # st.rerun() ถัดไปกลืนข้อความรอบนี้ → ฝากป้ายไว้โชว์รอบหน้า
                    _toast_ok(f"บันทึก {_added} เคสขึ้นบอร์ดกลางแล้ว" if _synced else
                              "บันทึกขึ้นบอร์ดกลางยังไม่สำเร็จ : ระบบจะลองซ้ำเองเมื่อเปิดหน้า ตารางผ่าตัด")
                    st.rerun()

        # ---- 🗑️ ล้างกระดานวันนี้ — ล็อก PIN เฉพาะผู้ดูแล (Mukky) ----
        #      (19 ก.ค. 2026: สลับกุญแจ — อัปโหลดฟรี / การลบต้องมี PIN)
        # 🙈 26 พ.ย. 2026 (มุกกี้สั่ง): ล้างกระดานเห็นเฉพาะรหัสผู้วิจัย · รหัสอื่นไม่เห็นตัวเลือกเลย
        if st.session_state.get('role') == 'admin':
          st.markdown("---")
        if st.session_state.get('role') == 'admin' and st.checkbox("🗑️ ล้างกระดานวันนี้ (สำหรับลบเคสทดสอบ) 🔒",
                       key="orb_clear_open",
                       help="ลบเคสทั้งหมดของวันนี้ออกจากบอร์ด+บอร์ดกลาง (ทุกเครื่อง) "
                            ": เฉพาะผู้วิจัย · ไม่กระทบสถิติย้อนหลัง"):
            # 👤 production 19 ก.ค. 2026: เช็กบทบาทจากหน้า login — ไม่ถามรหัสซ้ำ
            if st.session_state.get('role') != 'admin':
                st.caption("🔒 การล้างกระดานทำได้เฉพาะผู้วิจัย : ออกจากระบบ "
                           "แล้วเข้าใหม่ด้วยรหัสผู้ดูแลระบบ")
            else:
                _render_clear_board_body()


def _render_clear_board_body():
    """เนื้อใน 🗑️ ล้างกระดานวันนี้ — เรียกจากตัวเลือกใน render_csv_upload
    (อยู่หลังประตู PIN ของอัปโหลดแล้ว จึงไม่มีประตูซ้ำ)"""
    st.caption("ลบเคสทั้งหมดของวันนี้ออกจากบอร์ด + บอร์ดกลาง (ทุกเครื่อง) — "
               "ใช้เคลียร์ข้อมูลทดสอบ · ไม่กระทบสถิติย้อนหลัง/ฐานข้อมูลเคสที่ import")
    _ok_clear = st.checkbox("ยืนยันต้องการล้างกระดานวันนี้", key="orb_clear_ok")
    if st.button("🗑️ ล้างกระดานวันนี้", type="secondary", width='stretch',
                 disabled=not _ok_clear, key="orb_clear_btn"):
        st.session_state.patient_cases = []
        st.session_state['_or_demo'] = False
        st.session_state['_board_dirty'] = False          # ล้างแล้ว ไม่มีอะไรต้องเซฟ
        st.session_state['_board_dirty_ids'] = set()
        st.session_state['_board_was_restored'] = False
        _td = _now().date().isoformat()
        # 🧹 ล้างข้ามเครื่อง: เขียน payload "ว่าง" version+1 แทนการลบ key —
        #    ลบ key เฉยๆ เครื่องอื่นจะ fallback ไฟล์ local ตัวเอง แล้วเซฟเคสกลับมา
        #    (เคสผีคืนชีพ) · payload ว่างทำให้ทุกเครื่อง pull แล้วเห็นกระดานว่างจริง
        try:
            from main_or_db import load_board_state, save_board_state
            _ver = 0
            try:
                _s0 = load_board_state(_td)
                if _s0:
                    _ver = int(json.loads(_s0).get('version', 0) or 0)
            except Exception:
                pass
            _empty = json.dumps(
                {'date': _td, 'pii_kept': False, 'version': _ver + 1,
                 'saved_at': _now().isoformat(), 'cleared': True, 'cases': []},
                ensure_ascii=False)
            save_board_state(_td, _empty)
            st.session_state['_board_base_version'] = _ver + 1
        except Exception as _ex:
            st.session_state['_board_base_version'] = 0
            print(f"[clear_board] DB ล้มเหลว: {_ex}")
        try:                                              # ลบไฟล์ snapshot local ด้วย
            if _os.path.exists(_SNAPSHOT_PATH):
                _os.remove(_SNAPSHOT_PATH)
        except Exception:
            pass
        st.success("✅ ล้างกระดานวันนี้แล้ว (ทุกเครื่อง)")
        st.rerun()


# ═══════════════════════════════════════════════════════════════════════
# 🎓 โหมดสอนการใช้ (มุกกี้สั่ง 16 พ.ย. 2026 หลัง try out คนแรก)
# ───────────────────────────────────────────────────────────────────────
# ทำไมต้องมี: ผู้ทดลองใช้คนแรกทำตามใบขั้นตอนเองไม่ได้ ต้องให้ผู้วิจัยยืนอธิบาย
# → แถบภารกิจบนจอ บอกทีละขั้นว่าต้องทำอะไรที่ไหน มีป้ายชี้แถวที่ต้องกด
#   ขั้นที่ระบบดูผลได้เอง (รับเข้า เข้าห้อง เปลี่ยนคิว เสร็จ) ผ่านอัตโนมัติ
#   ขั้นที่เป็นการอ่าน/ดู (1, 6, 7) ผู้ใช้กด "ทำแล้ว ไปขั้นถัดไป" เอง
# ขอบเขต: แอป DEMO ตอนเปิดโหมดสาธิตเท่านั้น · ตัวชี้ขั้นเก็บใน session (ต่อเครื่อง)
# ข้อความของแต่ละขั้น = TRYOUT_STEPS ชุดเดียวกับหน้าต้อนรับและใบขั้นตอนในเอกสาร
#   try out : แก้เอกสารเมื่อไรต้องแก้ที่ TRYOUT_STEPS ด้วย
# ═══════════════════════════════════════════════════════════════════════
TRYOUT_STEPS = [
    ('1', 'อ่านตารางผ่าตัด',
     'มองหาเคส ทดสอบ 2 ห้อง OR8 บนตารางผ่าตัด แล้วอ่านว่าแบบจำลองทำนายว่าเคสนี้จะใช้ห้องผ่าตัดนานประมาณเท่าไร'),
    ('2', 'รับผู้ป่วยเข้า',
     'สมมติว่าผู้ป่วย ทดสอบ 2 มาถึงห้องผ่าตัดแล้ว ให้กดปุ่ม รับเข้า ที่แถวของเคสนี้ แล้วสังเกตว่าปุ่มเปลี่ยนเป็น เข้าห้อง และมีนาฬิกาเวลารอขึ้นมา'),
    ('3', 'นำผู้ป่วยเข้าห้อง',
     'กดปุ่ม เข้าห้อง ที่เคสเดิม แล้วสังเกตแถบความคืบหน้าเทียบกับเวลาที่แบบจำลองทำนาย'),
    # 🧹 23 พ.ย. 2026 (มุคกี้สั่ง): ระบบ minimal : ตัดขั้น เปลี่ยนคิวถัดไป ออก (ปุ่มถูกปิดแล้ว) เหลือ 6 ขั้น
    # 🔀 16 พ.ย. 2026 รอบ 4 (มุกกี้สั่ง): ทำงานบนหน้า ตารางผ่าตัด ให้จบก่อน (ขั้น 1-4)
    #    แล้วค่อยไปหน้า ภาพรวมวันนี้ และ สถิติย้อนหลัง ไม่ต้องกดข้ามหน้าไปมา
    ('4', 'ผ่าตัดเสร็จ',
     # 👀 17 พ.ย. 2026 (เจอตอนทดสอบแอปจริง): บนแถวไม่มีคำว่า ห้องรับ-ส่ง ให้เห็น → ให้สังเกตสิ่งที่เห็นจริงแทน
     'กดปุ่ม เสร็จ ที่เคส ทดสอบ 2 แล้วสังเกตว่าเคสย้ายลงไปอยู่ช่วง หลังผ่าตัด และปุ่มเปลี่ยนเป็น จำหน่าย'),
    ('5', 'ดูภาพรวมของวัน',
     'ไปที่หน้า ภาพรวมวันนี้ ดูไทม์ไลน์ห้องผ่าตัดว่าห้อง OR8 มีแถบของเคสที่ผ่าตัดเสร็จแล้วหรือไม่ และดูตัวเลขของวันว่าเสร็จแล้ว กำลังผ่าตัด และยังไม่ได้ผ่ากี่เคส'),
    ('6', 'ดูสถิติย้อนหลังและปิดระบบสาธิต',
     'ไปที่หน้า สถิติย้อนหลัง กดปุ่ม แสดงสถิติ โดยใช้ช่วงวันที่ที่ระบบตั้งไว้ แล้วดูหัวข้อ สถิติรายห้อง ว่าห้องใดมีจำนวนเคสมากที่สุด จากนั้นกลับไปหน้า ตารางผ่าตัด กดปุ่ม ⋯ มุมขวาบน กด ปิดโหมดสาธิต (ถ้ามีกล่องยืนยันขึ้นมา ให้กด ยืนยัน) และออกจากระบบ'),
]

_TUT_N = len(TRYOUT_STEPS)
_TUT_CASE = {1: '0002', 2: '0002', 3: '0002', 4: '0002'}   # 4 หลักท้าย HN ของเคสเป้าหมาย
_TUT_PAGE = {5: 'today', 6: 'history'}                                 # ขั้นที่ทำนอกหน้าตารางผ่าตัด
_TUT_PAGE_NAME = {'board': 'ตารางผ่าตัด', 'today': 'ภาพรวมวันนี้', 'history': 'สถิติย้อนหลัง'}
# 🎮 16 พ.ย. 2026 รอบ 2 (มุกกี้สั่ง: "ทำให้เหมือน tutorial เกม คนที่ไม่เก่งคอมเลยก็ทำได้")
#    แถบบนสุดอย่างเดียวไม่พอ เลื่อนลงแล้วมองไม่เห็นและไม่รู้ว่าต้องกดอะไรต่อ
#    → การ์ดลอยติดขอบล่างจอ (ตามไปทุกที่) + ฉายไฟแถวเป้าหมาย + ปุ่มที่ต้องกดกะพริบ
#    → ทุกขั้นต้องกดปุ่มในการ์ดเองจึงจะไปขั้นถัดไป (ไม่ข้ามเองอีกแล้ว)
#      ขั้นที่ต้องกดปุ่มบนตาราง : พอกดถูก การ์ดเปลี่ยนเป็นสีเขียว บอกว่าให้สังเกตอะไร แล้วค่อยไปต่อ
# _TUT_DO = สิ่งที่ต้องทำ (ประโยคเดียว ทำทีละอย่าง) · _TUT_SEE = สิ่งที่ให้สังเกตหลังทำสำเร็จ
# _TUT_BTN = ข้อความบนปุ่มของตารางที่ต้องกด (ใช้หาปุ่มมาทำให้กะพริบ)
_TUT_DO = {
    1: 'ดูแถวที่มีกรอบสีน้ำเงิน (เคส ทดสอบ 2 ห้อง OR8) แล้วอ่านบรรทัดที่ขึ้นต้นว่า ทำนายใช้ห้อง',
    2: 'สมมติว่าผู้ป่วย ทดสอบ 2 มาถึงห้องผ่าตัดแล้ว ให้กดปุ่ม รับเข้า ที่กะพริบอยู่ในแถวกรอบสีน้ำเงิน',
    3: 'เมื่อนำผู้ป่วยเข้าห้องผ่าตัด กดปุ่ม เข้าห้อง ที่กะพริบอยู่ในแถวกรอบสีน้ำเงิน',
    4: 'กดปุ่ม เสร็จ ที่กะพริบอยู่ในแถวกรอบสีน้ำเงิน (เคส ทดสอบ 2)',
    5: 'ดูไทม์ไลน์ว่าห้อง OR8 มีแถบของเคสที่ผ่าตัดเสร็จแล้วหรือไม่ และดูตัวเลขของวันว่าเสร็จแล้ว กำลังผ่าตัด และยังไม่ได้ผ่ากี่เคส',
    6: 'กดปุ่ม แสดงสถิติ แล้วดูหัวข้อ สถิติรายห้อง ว่าห้องใดมีจำนวนเคสมากที่สุด',
}
_TUT_SEE = {
    2: 'รับผู้ป่วยเข้ามารอผ่าตัดแล้ว สังเกตว่าปุ่มเปลี่ยนเป็น เข้าห้อง และมีนาฬิกาบอกว่าผู้ป่วยมารอกี่นาที',
    3: 'ผู้ป่วยเข้าห้องผ่าตัดแล้ว สังเกตแถบความคืบหน้าเทียบกับเวลาที่แบบจำลองทำนาย',
    4: 'ผ่าตัดเสร็จแล้ว สังเกตว่าเคสย้ายลงไปอยู่ช่วง หลังผ่าตัด และปุ่มเปลี่ยนเป็น จำหน่าย',
}
_TUT_BTN = {2: 'รับเข้า', 3: 'เข้าห้อง', 4: 'เสร็จ'}
_TUT_NEXT = {1: 'อ่านแล้ว ไปขั้นถัดไป', 5: 'ดูแล้ว ไปขั้นถัดไป', 6: 'ดูแล้ว ไปขั้นถัดไป'}


def _tut_case(cases, tail):
    """หาเคสสาธิตจาก 4 หลักท้ายของ HN (ใน session HN อาจเต็มหรือถูก mask เป็น …0002 แล้ว)"""
    import re as _re
    for c in cases or []:
        if c.get('_demo') and _re.sub(r'\D', '', str(c.get('hn') or ''))[-4:] == tail:
            return c
    return None


def tutorial_auto_done(step, cases) -> bool:
    """ขั้นนี้ทำเสร็จแล้วหรือยัง ดูจากสถานะเคสบนบอร์ด (logic ล้วน ทดสอบได้โดยไม่มี UI)
    ขั้นที่เป็นการอ่าน/ดู (1, 5, 6) ระบบดูเองไม่ได้ → คืน False เสมอ ผู้ใช้กดไปต่อเอง"""
    c2 = _tut_case(cases, '0002') or {}
    s2 = c2.get('status')
    if step == 2:
        return s2 in ('holding_pre', 'in_or', 'holding_post', 'recovery', 'discharged')
    if step == 3:
        return s2 in ('in_or', 'holding_post', 'recovery', 'discharged')
    if step == 4:
        return s2 in ('holding_post', 'recovery', 'discharged')
    return False


def tutorial_step(step, cases) -> int:
    """ตัวชี้ขั้นปัจจุบัน (1.._TUT_N · _TUT_N + 1 = ครบทุกขั้น)
    🎮 รอบ 2: ไม่เลื่อนผ่านขั้นที่ทำเสร็จเองอีกแล้ว ผู้ใช้ต้องกดปุ่มในการ์ดเองทุกขั้น
    (ขั้นที่ข้ามเองทำให้คนตามไม่ทัน ไม่ทันได้สังเกตผลของสิ่งที่เพิ่งกด)"""
    return min(max(0, int(step if step is not None else 1)), _TUT_N + 1)


# 🧭 16 พ.ย. 2026 รอบ 5 (มุกกี้สั่ง จากความเห็นผู้ทดลองใช้ : "ถ้าไม่มีคนมาบอก ก็ไม่รู้ว่าระบบทำงานอย่างไร")
#    การแนะนำระบบก่อนฝึกกด = ขั้น 0 ของโหมดสอน เดินทีละป้ายด้วยปุ่ม ถัดไป / ย้อนกลับ
#    แต่ละป้าย : (หัวข้อ, คำอธิบาย, เป้าที่ฉายไฟ) · เป้า : tabs = แถบแท็บ · head = หัวกลุ่มบนตาราง
#    row = แถวของเคส (4 หลักท้าย HN) · btn = ปุ่มในแถวนั้น
_TUT_TOUR = [
    ('OR Flow คืออะไร',
     'OR Flow คือกระดานติดตามผู้ป่วยของห้องผ่าตัด ผู้ป่วย 1 คนคือ 1 แถว พยาบาลกดปุ่มเมื่อผู้ป่วยเปลี่ยนสถานะ '
     'ระบบจะบันทึกเวลาให้เอง และแบบจำลองจะทำนายว่าแต่ละเคสใช้ห้องผ่าตัดนานเท่าไร', {}),
    ('ระบบมี 4 หน้า',
     'เปลี่ยนหน้าได้จากแท็บด้านบน ตารางผ่าตัด คือหน้าทำงานหลัก ใช้กดบันทึกสถานะผู้ป่วย '
     'ภาพรวมวันนี้ คือสรุปสถานการณ์ของทุกห้องในวันนี้ สถิติย้อนหลัง คือตัวเลขสรุปของวันที่ผ่านมา '
     'และ ตั้งค่าห้องผ่าตัด คือหน้าสำหรับเปิดปิดห้องและปรับการแสดงผลของจอ', {'tabs': 1}),
    ('ช่วงที่ 1 : ก่อนผ่าตัด',
     'ตารางผ่าตัดแบ่งเป็น 3 ช่วงเรียงจากบนลงล่าง ช่วงแรกคือ ก่อนผ่าตัด เป็นเคสที่ผู้ป่วยยังไม่มา '
     'หรือมาถึงแล้วและกำลังรอ จัดกลุ่มตามห้องผ่าตัด', {'head': 'ก่อนผ่าตัด'}),
    ('หนึ่งแถวคือผู้ป่วยหนึ่งคน',
     'ในแถวจะเห็นคิว เวลานัด ชื่อผู้ป่วย หัตถการ แพทย์ และสถานะ '
     'บรรทัดล่างที่มีรูปหุ่นยนต์คือเวลาที่แบบจำลองทำนายว่าเคสนี้จะใช้ห้องผ่าตัดกี่นาที', {'row': '0002'}),
    ('สีของแถว',
     'แถวสีแดงคือเคสฉุกเฉิน แถวสีเหลืองคือผู้ป่วยที่รอผ่าตัดนาน ส่วนแถวปกติเป็นพื้นสีขาว', {'row': '0002'}),
    ('ปุ่มท้ายแถว',
     'ปุ่มนี้คือสิ่งที่ต้องกดเมื่อผู้ป่วยเปลี่ยนสถานะ ชื่อปุ่มจะเปลี่ยนไปตามลำดับ คือ รับเข้า เข้าห้อง เสร็จ และจำหน่าย '
     'ทุกครั้งที่กด ระบบบันทึกเวลาให้เอง ไม่ต้องพิมพ์ (ตอนนี้ยังไม่ต้องกด)', {'row': '0002', 'btn': 'รับเข้า'}),
    ('ช่วงที่ 2 : ระยะผ่าตัด',
     'เป็นเคสที่กำลังผ่าตัดอยู่ มีแถบแสดงเวลาที่ผ่านไปเทียบกับเวลาที่แบบจำลองทำนาย '
     'ถ้าใช้เวลามากกว่าที่ทำนายไว้ ข้างแถบจะบอกว่าเกินมากี่นาที', {'head': 'ระยะผ่าตัด'}),
    ('ช่วงที่ 3 : หลังผ่าตัด',
     'เป็นเคสที่ผ่าตัดเสร็จแล้วและรอจำหน่าย เมื่อกดจำหน่าย เคสจะย้ายไปอยู่ในรายการ จำหน่ายแล้ววันนี้ '
     f'ต่อจากนี้จะเป็นการฝึกกดจริง {_TUT_N} ขั้นตอน', {'head': 'หลังผ่าตัด'}),
]


# 🗂️ 16 พ.ย. 2026 รอบ 6 (มุกกี้สั่ง): ก่อนให้ดูข้อมูลในหน้า ภาพรวมวันนี้ อธิบายก่อนว่าหน้านี้มีส่วนอะไร แต่ละส่วนมีไว้ทำอะไร
#    ป้ายย่อยของขั้นฝึกกด : {ขั้น: [(หัวข้อ, คำอธิบาย, ชื่อหัวส่วนบนจอที่จะตีกรอบ), ...]} เดินจบแล้วจึงขึ้นโจทย์ของขั้นนั้น
_TUT_SUB = {
    5: [
        ('ส่วนที่ 1 : แจ้งเตือน',
         'หน้า ภาพรวมวันนี้ มี 3 ส่วน ส่วนแรกคือ แจ้งเตือน เป็นรายการผู้ป่วยที่มารอผ่าตัดนาน '
         'การ์ดสีเหลืองคือรอนานเกิน 45 นาที การ์ดสีแดงคือรอนานเกิน 60 นาที เมื่อรับทราบแล้วให้กดปุ่ม รับทราบ ท้ายแถบ แถบจะเปลี่ยนเป็นสีเทา', 'แจ้งเตือน'),
        ('ส่วนที่ 2 : สถานการณ์ห้องผ่าตัด',
         'เป็นไทม์ไลน์ของทุกห้อง หนึ่งแถวคือหนึ่งห้อง แถบสีเทาคือเคสที่เสร็จแล้ว แถบสีเขียวคือเคสที่กำลังผ่าตัด '
         'กรอบเส้นประคือเคสที่ยังไม่เริ่ม ใช้ดูว่าแต่ละห้องทำถึงไหนแล้วและจะเลิกประมาณกี่โมง', 'สถานการณ์ห้องผ่าตัด'),
        ('ส่วนที่ 3 : ตัวเลขของวัน',
         'เป็นตัวเลขสรุปของวันนี้ คือ เคสที่เสร็จแล้ว กำลังผ่าตัด ยังไม่ได้ผ่า และเลื่อน/ยกเลิก '
         'ใช้ดูภาพรวมภาระงานของวันได้ในครั้งเดียว', 'ตัวเลขของวัน'),
    ],
}


def tutorial_sub_view(step, idx):
    """ป้ายย่อยที่ idx ของขั้นฝึกกด step (logic ล้วน) · ไม่มีป้ายย่อย/เดินครบแล้ว = None"""
    subs = _TUT_SUB.get(step) or []
    if not (0 <= int(idx or 0) < len(subs)):
        return None
    title, text, head = subs[int(idx or 0)]
    return {'mode': 'tour', 'title': title, 'text': text, 'tab': '', 'btn': '', 'row': None,
            'head': head, 'tabs': 0, 'next': 'ถัดไป'}


def tutorial_tour_view(idx, page_key) -> dict:
    """สิ่งที่การ์ดต้องแสดงในป้ายแนะนำระบบที่ idx (logic ล้วน) · โครงเดียวกับ tutorial_view"""
    idx = min(max(0, int(idx or 0)), len(_TUT_TOUR) - 1)
    if page_key != 'board':
        return {'mode': 'goto', 'title': 'แนะนำระบบ', 'next': '', 'tab': 'ตารางผ่าตัด', 'btn': '', 'row': None,
                'head': '', 'tabs': 0, 'text': 'กดแท็บ ตารางผ่าตัด ที่กะพริบอยู่ด้านบนสุดของหน้าจอ'}
    title, text, tg = _TUT_TOUR[idx]
    return {'mode': 'tour', 'title': title, 'text': text, 'tab': '', 'btn': tg.get('btn', ''),
            'row': tg.get('row'), 'head': tg.get('head', ''), 'tabs': tg.get('tabs', 0),
            'next': 'เริ่มฝึกกด' if idx == len(_TUT_TOUR) - 1 else 'ถัดไป'}


def tutorial_view(step, page_key, cases) -> dict:
    """สิ่งที่การ์ดโหมดสอนต้องแสดงในขั้นนี้ (logic ล้วน ทดสอบได้โดยไม่มี UI)
    mode : 'do' = รอให้ทำ · 'done' = ทำสำเร็จแล้ว รอกดไปต่อ · 'goto' = ต้องไปอีกหน้าก่อน
           'look' = ขั้นอ่าน/ดู กดไปต่อเอง · 'end' = ครบทุกขั้น"""
    if step > _TUT_N:
        return {'mode': 'end', 'title': f'ทำครบทั้ง {_TUT_N} ขั้นตอนแล้ว',
                'text': ('กดปุ่ม ⋯ ที่กะพริบอยู่มุมขวาบน แล้วกด ปิดโหมดสาธิต (ถ้ามีกล่องยืนยันขึ้นมา ให้กด ยืนยัน) '
                         'จากนั้นโปรดตอบแบบสอบถาม SUS ที่ผู้วิจัยแจกให้') if page_key == 'board' else
                        'กดแท็บ ตารางผ่าตัด ที่กะพริบอยู่ด้านบนสุดของหน้าจอ',
                'next': '', 'tab': '' if page_key == 'board' else 'ตารางผ่าตัด',
                'btn': '⋯' if page_key == 'board' else '', 'row': None}
    title = TRYOUT_STEPS[step - 1][1]
    need = _TUT_PAGE.get(step, 'board')
    if need != page_key:
        return {'mode': 'goto', 'title': title, 'next': '', 'tab': _TUT_PAGE_NAME[need], 'btn': '', 'row': None,
                'text': f'กดแท็บ {_TUT_PAGE_NAME[need]} ที่กะพริบอยู่ด้านบนสุดของหน้าจอ'}
    row = _TUT_CASE.get(step)
    if step in _TUT_SEE:
        if tutorial_auto_done(step, cases):
            return {'mode': 'done', 'title': title, 'text': _TUT_SEE[step], 'tab': '', 'btn': '', 'row': row,
                    'next': 'ไปขั้นถัดไป'}
        return {'mode': 'do', 'title': title, 'text': _TUT_DO[step], 'next': '', 'tab': '',
                'btn': _TUT_BTN[step], 'row': row}
    return {'mode': 'look', 'title': title, 'text': _TUT_DO[step], 'next': _TUT_NEXT[step], 'tab': '',
            'btn': '', 'row': row}


_TUT_CSS = (
    '<style>'
    '.st-key-tutcard{position:fixed;left:50%;bottom:14px;transform:translateX(-50%);'
    'width:min(760px,94vw);z-index:999980;background:#ffffff;border:3px solid #2563eb;'
    'border-radius:16px;box-shadow:0 10px 36px rgba(15,23,42,.35);padding:14px 18px 12px;gap:.5rem;}'
    '.st-key-tutcard.tut-ok,.st-key-tutcard:has(.tut-ok){border-color:#16a34a;background:#f0fdf4;}'
    '.st-key-tutcard button[kind="primary"]{min-height:56px;}'
    '.st-key-tutcard button[kind="primary"] p{font-size:20px;font-weight:700;}'
    '.st-key-tutcard button:not([kind="primary"]){min-height:34px;border:none !important;'
    'background:transparent !important;box-shadow:none !important;}'
    '.st-key-tutcard button:not([kind="primary"]) p{font-size:14px;color:#64748b;text-decoration:underline;}'
    '.st-key-tutcard iframe{display:none;}'
    '.stMain .block-container,[data-testid="stMainBlockContainer"]{padding-bottom:300px !important;}'
    '.tut-spot{position:relative;z-index:60;background:#ffffff;border-radius:12px;scroll-margin-top:90px;'
    'outline:4px solid #2563eb;outline-offset:5px;box-shadow:0 0 0 9999px rgba(15,23,42,.38);}'
    '.tut-head{outline:4px solid #2563eb;outline-offset:6px;border-radius:10px;scroll-margin-top:90px;'
    'animation:tutpulse 1.1s infinite;}'
    '@keyframes tutpulse{0%{box-shadow:0 0 0 0 rgba(37,99,235,.75);}'
    '70%{box-shadow:0 0 0 16px rgba(37,99,235,0);}100%{box-shadow:0 0 0 0 rgba(37,99,235,0);}}'
    '.tut-btn{animation:tutpulse 1.1s infinite;outline:4px solid #2563eb !important;'
    'outline-offset:2px;border-radius:10px;position:relative;z-index:61;}'
    '@keyframes tutbob{0%,100%{transform:translateY(0);}50%{transform:translateY(-7px);}}'
    # 👆 17 พ.ย. 2026 (เจอตอนทดสอบบนแอปจริง): Chrome จริงไม่ยิง unload ตอน iframe สคริปต์ถูกถอด
    #    นิ้วชี้จึงค้างบนจอหลังปิดโหมดสอน → ให้นิ้วมีตัวตนจาก CSS ชุดนี้เท่านั้น (รูปนิ้วมาจาก ::before
    #    ตำแหน่ง fixed ก็มาจากตรงนี้) พอการ์ดหาย CSS หายตาม นิ้วที่ค้างจะกลายเป็นกล่องว่างมองไม่เห็นเอง
    '.tut-finger{position:fixed;z-index:62;font-size:34px;line-height:1;pointer-events:none;'
    'animation:tutbob .8s infinite;filter:drop-shadow(0 2px 3px rgba(0,0,0,.35));}'
    '.tut-finger::before{content:"👆";}'
    '.tut-finger.tut-off{display:none;}'
    '</style>')

# สคริปต์ชี้เป้า : รันใน iframe ซ่อน แล้วแต่งหน้าหลัก (ฉายไฟแถว · ปุ่ม/แท็บกะพริบ · นิ้วชี้ · เลื่อนจอไปหา)
#   วนทุก 0.4 วิ เพราะบอร์ดวาดใหม่ทุก 30 วิ class ที่ใส่ไว้จะหายตาม · iframe ตายเมื่อขั้นเปลี่ยน
_TUT_JS = r"""<script>
(function(){
  const CFG = __CFG__;
  const d = window.parent.document;
  let scrolled = false, t0 = Date.now();
  function findBtn(root, label){
    if(!label) return null;
    const bs = Array.from(root.querySelectorAll('button'));
    return bs.find(b => b.offsetParent && b.innerText.trim().replace(/\s+/g,' ').indexOf(label) >= 0) || null;
  }
  function tick(){
    let spot = null, btn = null;
    const a = d.querySelector('.tut-anchor');
    if(a){
      let ec = a.closest('[data-testid="stElementContainer"]') || a.closest('.element-container');
      let n = ec ? ec.nextElementSibling : null;
      while(n && !(n.querySelector && (n.querySelector('button') || n.querySelector('iframe')
            || n.matches('[data-testid="stHorizontalBlock"]')))) n = n.nextElementSibling;
      spot = n;
    }
    if(CFG.head){
      const hs = Array.from(d.querySelectorAll('[data-testid="stElementContainer"]'));
      spot = hs.find(e => { if(!e.offsetParent) return false; const t = e.innerText.trim(); const i = t.indexOf(CFG.head);
                            return i === 0 || (i > 0 && i <= 4 && t.length <= CFG.head.length + 6); }) || null;
    }
    if(CFG.tabs){
      spot = d.querySelector('[data-testid="stRadio"] [role="radiogroup"]') || d.querySelector('[role="radiogroup"]');
    }
    if(CFG.tab){
      const ls = Array.from(d.querySelectorAll('[data-testid="stRadio"] label, [role="radiogroup"] label'));
      btn = ls.find(l => l.innerText.indexOf(CFG.tab) >= 0) || null;
    } else if(CFG.btn === '⋯'){
      btn = Array.from(d.querySelectorAll('[data-testid="stPopoverButton"], [data-testid="stPopover"] button'))
              .find(b => b.offsetParent && b.innerText.indexOf('⋯') >= 0) || null;
    } else if(CFG.btn && spot){
      btn = findBtn(spot, CFG.btn);
    }
    if(btn && CFG.pick){   // กล่องตัวเลือกเปิดอยู่ → ย้ายไปชี้ตัวเลือกที่ต้องกดแทน
      const pb = Array.from(d.querySelectorAll('[data-testid="stPopoverBody"] button'))
                   .find(b => b.offsetParent && b.innerText.indexOf(CFG.pick) >= 0);
      if(pb) btn = pb;
    }
    const SC = CFG.head ? 'tut-head' : 'tut-spot';   // หัวกลุ่ม : ตีกรอบอย่างเดียว ไม่หรี่จอ (ต้องเห็นแถวข้างใต้ชัด)
    d.querySelectorAll('.tut-spot,.tut-head').forEach(e => { if(e !== spot || !e.classList.contains(SC)) e.classList.remove('tut-spot','tut-head'); });
    d.querySelectorAll('.tut-btn').forEach(e => { if(e !== btn) e.classList.remove('tut-btn'); });
    if(spot && !spot.classList.contains(SC)) spot.classList.add(SC);
    if(btn && !btn.classList.contains('tut-btn')) btn.classList.add('tut-btn');
    let f = d.getElementById('tut-finger');
    if(btn){
      if(!f){ f = d.createElement('div'); f.id = 'tut-finger'; f.className = 'tut-finger';
              d.body.appendChild(f); }
      const r = btn.getBoundingClientRect();
      f.style.left = (r.left + r.width/2 - 17) + 'px';
      f.style.top = (r.bottom + 6) + 'px';
      f.classList.toggle('tut-off', r.bottom < 0 || r.top > window.parent.innerHeight);
    } else if(f){ f.remove(); }
    const tgt = btn || spot;
    if(!scrolled && tgt && Date.now() - t0 > 500){
      scrolled = true;
      try{ tgt.scrollIntoView({block: CFG.head ? 'start' : 'center', behavior:'smooth'}); }catch(e){}
    }
  }
  const iv = setInterval(tick, 400); tick();
  const bye = function(){
    clearInterval(iv);
    d.querySelectorAll('.tut-spot,.tut-head').forEach(e => e.classList.remove('tut-spot','tut-head'));
    d.querySelectorAll('.tut-btn').forEach(e => e.classList.remove('tut-btn'));
    const f = d.getElementById('tut-finger'); if(f) f.remove();
  };
  window.addEventListener('pagehide', bye); window.addEventListener('unload', bye);
})();
</script>"""


# คำอธิบายสั้นของแต่ละขั้น ใช้ในกล่องถามก่อนเริ่มโหมดสอน (ขั้นนี้คืออะไร ไม่ใช่วิธีกด)
_TUT_WHAT = {
    1: 'ดูว่าแบบจำลองทำนายเวลาใช้ห้องผ่าตัดของเคสไว้เท่าไร',
    2: 'บันทึกว่าผู้ป่วยมาถึงห้องผ่าตัดแล้ว ระบบเริ่มจับเวลารอ',
    3: 'บันทึกว่าผู้ป่วยเข้าห้องผ่าตัดแล้ว ระบบเริ่มนับเวลาเทียบกับที่ทำนาย',
    4: 'บันทึกว่าผ่าตัดเสร็จ ผู้ป่วยออกจากห้องผ่าตัดแล้ว',
    5: 'ดูไทม์ไลน์และจำนวนเคสของทุกห้องในวันนี้',
    6: 'ดูจำนวนเคสและสถิติของแต่ละห้องย้อนหลัง แล้วปิดโหมดสาธิต',
}


# ═══════════════════════════════════════════════════════════════════════
# 🎓 โหมดสอนการใช้ของระบบจริง (มุกกี้สั่ง 20 พ.ย. 2026)
# เฉพาะหน้า ตารางผ่าตัด · แบบ tutorial ในเกม : การ์ดลอย + ฉายไฟแถว + นิ้วชี้ปุ่ม
# ผู้ใช้ "ไม่ต้องกดจริง" เดินด้วยปุ่ม ถัดไป / ย้อนกลับ ในการ์ดเท่านั้น
# บอร์ดเป็นผู้ป่วยจริง → ระหว่างสอน ปุ่มบนตารางถูกปิดการกดไว้ กันบันทึกเวลาผิดโดยไม่ตั้งใจ
# เป้าของแต่ละป้ายเลือกจากเคสที่อยู่บนบอร์ดตอนนั้น (ไม่มีเคสในสถานะนั้น = อธิบายอย่างเดียว)
# ป้ายที่ข้อความซ้ำกับการแนะนำระบบของแอป DEMO ดึงจาก _TUT_TOUR ชุดเดียวกัน (แก้ที่เดียว)
#   เป้า : head = หัวกลุ่ม · st = สถานะของเคสที่จะฉายไฟ · btn = ปุ่มในแถวที่นิ้วชี้
# ═══════════════════════════════════════════════════════════════════════
_PRE = ('not_arrived', 'holding_pre')
_TUT_PROD = [
    (_TUT_TOUR[0][0], _TUT_TOUR[0][1], {}),
    (_TUT_TOUR[2][0], _TUT_TOUR[2][1], {'head': 'ก่อนผ่าตัด'}),
    (_TUT_TOUR[3][0], _TUT_TOUR[3][1], {'st': _PRE}),
    (_TUT_TOUR[4][0], _TUT_TOUR[4][1], {'st': _PRE}),
    ('ปุ่ม รับเข้า',
     'เมื่อผู้ป่วยมาถึงห้องผ่าตัด ให้กดปุ่ม รับเข้า ที่ท้ายแถวของผู้ป่วยรายนั้น '
     'ระบบจะบันทึกเวลาและเริ่มจับเวลารอให้เอง', {'st': ('not_arrived',), 'btn': 'รับเข้า'}),
    ('ปุ่ม เข้าห้อง',
     'เมื่อนำผู้ป่วยเข้าห้องผ่าตัด ให้กดปุ่ม เข้าห้อง ระบบจะเริ่มนับเวลาเทียบกับเวลาที่แบบจำลองทำนาย '
     'ถ้าห้องนั้นยังมีเคสที่ลืมกดเสร็จ ระบบจะกดเสร็จเคสเดิมให้เอง',
     {'st': ('holding_pre',), 'btn': 'เข้าห้อง'}),
    (_TUT_TOUR[6][0], _TUT_TOUR[6][1], {'head': 'ระยะผ่าตัด'}),
    ('ปุ่ม เสร็จ',
     'เมื่อผ่าตัดเสร็จและผู้ป่วยออกจากห้องแล้ว ให้กดปุ่ม เสร็จ ครั้งเดียว เคสจะย้ายลงไปช่วง หลังผ่าตัด '
     'ถ้าไม่ได้กดจำหน่าย ระบบจะจำหน่ายให้เองเมื่อเสร็จเกิน 3 ชั่วโมง',
     {'st': ('in_or',), 'btn': 'เสร็จ'}),
    (_TUT_TOUR[7][0], _TUT_TOUR[7][1].split('ต่อจากนี้')[0].strip(), {'head': 'หลังผ่าตัด'}),
    ('ปุ่ม ✏️ ท้ายแถว',
     'ถ้ากดผิดหรือต้องการแก้ไข ให้กด ✏️ ที่ท้ายแถว จะมีรายการให้เลือก คือ ย้อนกลับหนึ่งขั้น '
     'แก้เวลาทำนาย ย้ายห้อง และเลื่อน/ยกเลิกเคส', {'st': _PRE + ('in_or',), 'btn': '✏️'}),
    ('ปุ่ม ⋯ มุมขวาบน',
     'เครื่องมือที่ใช้วันละครั้งอยู่ในปุ่มนี้ คือ อัปโหลดตารางวันนี้ เพิ่มเคส และวิธีใช้บอร์ด',
     {'btn': '⋯'}),
]


def tutorial_prod_view(idx, cases) -> dict:
    """สิ่งที่การ์ดโหมดสอนของระบบจริงต้องแสดงในป้ายที่ idx (logic ล้วน ทดสอบได้โดยไม่มี UI)
    case = เคสบนบอร์ดที่จะฉายไฟ (None = ไม่มีเคสในสถานะนั้นตอนนี้ หรือป้ายนี้ไม่ชี้แถว)
    miss = True เมื่อป้ายนี้ควรชี้แถวแต่บนบอร์ดไม่มีเคสให้ชี้"""
    idx = min(max(0, int(idx or 0)), len(_TUT_PROD) - 1)
    title, text, tg = _TUT_PROD[idx]
    case, want = None, tg.get('st')
    if want:
        pool = [c for c in (cases or []) if c.get('status') in want]
        if tg.get('q'):
            # ปุ่ม คิวถัดไป ไม่ขึ้นที่เคสแรกของห้อง → เลือกเคสที่ไม่ใช่เคสแรกของห้องตัวเองก่อน
            seen, later = set(), []
            for c in pool:
                r = c.get('or_room_assigned') or c.get('room')
                if r in seen:
                    later.append(c)
                seen.add(r)
            pool = later or pool
        case = pool[0] if pool else None
    return {'mode': 'tour', 'title': title, 'text': text, 'btn': tg.get('btn', ''),
            'head': tg.get('head', ''), 'case': case, 'miss': bool(want and case is None),
            'pos': idx + 1, 'total': len(_TUT_PROD),
            'next': 'จบการแนะนำ' if idx == len(_TUT_PROD) - 1 else 'ถัดไป'}


def _render_tutorial_prod(page_key, cases):
    """🎓 การ์ดโหมดสอนของระบบจริง · คืน (เคสเป้าหมาย, '') แบบเดียวกับ render_tutorial"""
    ss = st.session_state
    if page_key != 'board' or ss.get('role') == 'room' or ss.get('_tut_on') is not True:
        return None, ''
    cases = cases if cases is not None else (ss.get('patient_cases') or [])
    if not cases:
        return None, ''
    _i = min(max(0, int(ss.get('_tut_tour', 0) or 0)), len(_TUT_PROD) - 1)
    v = tutorial_prod_view(_i, cases)
    _dots = ''.join(
        f'<span style="width:22px;height:8px;border-radius:4px;'
        f'background:{"#2563eb" if k < v["pos"] else "#60a5fa" if k == v["pos"] else "#dbeafe"};"></span>'
        for k in range(1, v['total'] + 1))
    with st.container(key='tutcard'):
        st.markdown(
            _TUT_CSS
            # 🔒 ระหว่างสอน ปุ่มบนหน้าจอกดไม่ได้ (ผู้ป่วยจริง) เหลือเฉพาะปุ่มในการ์ดนี้
            + '<style>.stMain button{pointer-events:none;}'
              '.st-key-tutcard button{pointer-events:auto;}</style>'
            + '<div class="tut-do" style="margin-bottom:1rem;">'
            '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
            '<span style="background:#2563eb;color:#fff;border-radius:999px;padding:2px 12px;'
            'font-size:14px;font-weight:700;">โหมดสอนการใช้</span>'
            f'<span style="font-size:15px;color:#1e3a8a;font-weight:700;">แนะนำ {v["pos"]} จาก {v["total"]}</span>'
            f'<span style="display:flex;gap:4px;">{_dots}</span></div>'
            f'<div style="font-size:21px;font-weight:800;color:#0f172a;margin-top:6px;">🧭 {v["title"]}</div>'
            f'<div style="font-size:18px;color:#334155;line-height:1.6;margin-top:2px;">{v["text"]}</div>'
            '<div style="font-size:15px;color:#64748b;margin-top:4px;">'
            + ('ตอนนี้บนตารางไม่มีเคสในสถานะนี้ จึงไม่มีแถวให้ชี้'
               if v['miss'] else 'ดูอย่างเดียว ยังไม่ต้องกดปุ่มบนตาราง')
            + '</div></div>',
            unsafe_allow_html=True)
        if st.button(v['next'], key="tutp_next", type='primary', width='stretch'):
            if _i < len(_TUT_PROD) - 1:
                ss['_tut_tour'] = _i + 1
            else:
                ss['_tut_on'], ss['_tut_tour'] = False, 0
            _rerun_board()
        _c1, _c2, _c3 = st.columns([1, 1.2, 1.8])
        with _c1:
            if _i > 0 and st.button("ย้อนกลับ", key="tutp_back"):
                ss['_tut_tour'] = _i - 1
                _rerun_board()
        with _c2:
            if st.button("ปิดโหมดสอน", key="tutp_off",
                         help="ซ่อนการ์ดนี้ เปิดใหม่ได้จากปุ่ม เปิดโหมดสอนการใช้ บนหัวตารางผ่าตัด"):
                ss['_tut_on'], ss['_tut_tour'] = False, 0
                _rerun_board()
        import json as _json
        import streamlit.components.v1 as _stc
        _stc.html(_TUT_JS.replace('__CFG__', _json.dumps(
            {'k': f'prod-{_i}', 'tab': '', 'btn': v['btn'], 'head': v['head'], 'tabs': 0, 'pick': ''},
            ensure_ascii=False)), height=0)
    return v['case'], ''


def _render_tutorial_ask():
    """🙋 กล่องถามกลางจอหลังกดเปิดโหมดสาธิต : เริ่มโหมดสอนการใช้หรือไม่ + อธิบายว่าแต่ละขั้นคืออะไร
    ใช้กล่องในหน้าแทน st.dialog เหตุผลเดียวกับ _render_demo_switch_confirm (บอร์ดอยู่ใน fragment)"""
    ss = st.session_state
    _rows = ''.join(
        '<div style="display:flex;gap:10px;align-items:flex-start;margin-top:7px;">'
        '<span style="flex:0 0 28px;height:28px;border-radius:50%;background:#2563eb;color:#fff;'
        f'font-weight:700;font-size:15px;display:flex;align-items:center;justify-content:center;">{n}</span>'
        f'<span style="font-size:16px;color:#334155;line-height:1.45;"><b style="color:#0f172a;">{t}</b>'
        f' : {_TUT_WHAT[int(n)]}</span></div>'
        for n, t, _x in TRYOUT_STEPS)
    with st.container(key='tutask'):
        st.markdown(
            '<style>'
            '.st-key-tutask{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);'
            'width:min(680px,94vw);max-height:92vh;overflow:auto;z-index:999985;background:#ffffff;'
            'border:3px solid #2563eb;border-radius:18px;padding:20px 24px 18px;'
            'box-shadow:0 0 0 9999px rgba(15,23,42,.55);}'
            '.st-key-tutask button{min-height:56px;}'
            '.st-key-tutask button p{font-size:19px;font-weight:700;}'
            '</style>'
            '<div style="margin-bottom:1rem;">'
            '<div style="font-size:24px;font-weight:800;color:#0f172a;">🎓 เริ่มโหมดสอนการใช้หรือไม่</div>'
            '<div style="font-size:16px;color:#475569;margin-top:4px;line-height:1.5;">'
            f'ระบบจะแนะนำหน้าจอของ OR Flow ก่อน แล้วพาฝึกกดทีละขั้นรวม {_TUT_N} ขั้นตอน '
            'โดยมีนิ้วชี้ปุ่มที่ต้องกดให้</div>'
            f'{_rows}</div>',
            unsafe_allow_html=True)
        _y, _n = st.columns(2)
        with _y:
            if st.button("ใช่", key="tut_ask_yes", type='primary', width='stretch'):
                # 🧭 รอบ 5: เริ่มที่การแนะนำระบบ (ขั้น 0) ก่อนเข้าการฝึกกด
                ss['_tut_on'], ss['_tut_step'], ss['_tut_tour'] = True, 0, 0
                _rerun_board()
        with _n:
            if st.button("ไม่", key="tut_ask_no", width='stretch',
                         help="เปิดโหมดสอนทีหลังได้จากปุ่ม ⋯ มุมขวาบนของหน้า ตารางผ่าตัด"):
                ss['_tut_on'] = False
                _rerun_board()


def render_tutorial(page_key, cases=None):
    """🎓 การ์ดโหมดสอนการใช้ (ลอยติดขอบล่างจอ) · page_key = 'board' | 'today' | 'history'
    คืน (เคสเป้าหมาย, '') ให้หน้าตารางผ่าตัดวางหมุดหน้าแถว · หน้าอื่น/ไม่แสดง = (None, '')"""
    ss = st.session_state
    try:
        if str(st.secrets.get('instance_mode', '')).lower() != 'demo':
            # 🎓 23 พ.ย. 2026 (มุกกี้สั่ง): ระบบจริงไม่มีโหมดสอนแล้ว (เดิม 20 พ.ย. มีแบบชี้ปุ่ม
            #    _render_tutorial_prod ยังเก็บไว้ในไฟล์ ถ้าจะคืนให้เรียกฟังก์ชันนั้นตรงนี้)
            ss['_tut_on'] = False    # กันการ์ด/ล็อกปุ่มค้างจาก session ที่เปิดไว้ก่อนอัปเดต
            return None, ''
    except Exception as _tpx:
        print(f"[tutorial] โหมดสอนของระบบจริงแสดงไม่สำเร็จ: {_tpx}")
        ss['_tut_on'] = False        # กันค้าง : การ์ดพังแล้วปุ่มบนจอต้องกลับมากดได้ในรอบถัดไป
        return None, ''
    # 🙋 16 พ.ย. 2026 รอบ 3 (มุกกี้สั่ง): ไม่เปิดโหมดสอนเอง · กดเปิดโหมดสาธิตก่อน แล้วถามว่าจะเริ่มหรือไม่
    #    _tut_on : 'ask' = เพิ่งเปิดโหมดสาธิต รอคำตอบ · True = กำลังสอน · False/ไม่มีค่า = ไม่สอน
    _on = ss.get('_tut_on', False)
    if ss.get('role') == 'room' or not ss.get('_or_demo') or not _on:
        return None, ''
    cases = cases if cases is not None else (ss.get('patient_cases') or [])
    if not any(c.get('_demo') for c in cases):
        return None, ''
    if _on == 'ask':
        if page_key == 'board':
            _render_tutorial_ask()
        return None, ''
    step = tutorial_step(ss.get('_tut_step', 0), cases)   # ยังไม่เคยเริ่ม = เริ่มที่การแนะนำระบบ (ขั้น 0)
    ss['_tut_step'] = step
    _tour = (step == 0)
    _ti = min(max(0, int(ss.get('_tut_tour', 0) or 0)), len(_TUT_TOUR) - 1)
    v = tutorial_tour_view(_ti, page_key) if _tour else tutorial_view(step, page_key, cases)
    # 🗂️ ป้ายย่อยของขั้นนี้ (ถ้ามี) ขึ้นก่อนโจทย์ · _tut_sub = (ขั้น, ลำดับป้าย) ขั้นเปลี่ยน = เริ่มนับใหม่
    _sk = ss.get('_tut_sub') or (step, 0)
    _si = _sk[1] if _sk[0] == step else 0
    _sub = tutorial_sub_view(step, _si) if (not _tour and v['mode'] == 'look') else None
    if _sub:
        v = _sub
    _ok = v['mode'] == 'done'
    _pos, _tot = (_ti + 1, len(_TUT_TOUR)) if _tour else (step, _TUT_N)
    _badge = ('ครบแล้ว' if v['mode'] == 'end' else
              f'แนะนำระบบ {_pos} จาก {_tot}' if _tour else f'ฝึกกด ขั้นที่ {step} จาก {_TUT_N}')
    _dots = ''.join(
        f'<span style="width:26px;height:8px;border-radius:4px;'
        f'background:{"#2563eb" if k < _pos else "#60a5fa" if k == _pos else "#dbeafe"};"></span>'
        for k in range(1, _tot + 1))
    _icon = '✅' if _ok else '🎉' if v['mode'] == 'end' else '🧭' if v['mode'] == 'tour' else '👉'
    _col = '#15803d' if _ok else '#1d4ed8'
    with st.container(key='tutcard'):
        st.markdown(
            _TUT_CSS
            + f'<div class="{"tut-ok" if _ok else "tut-do"}" style="margin-bottom:1rem;">'
            '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
            '<span style="background:#2563eb;color:#fff;border-radius:999px;padding:2px 12px;'
            'font-size:14px;font-weight:700;">โหมดสอนการใช้</span>'
            f'<span style="font-size:15px;color:#1e3a8a;font-weight:700;">{_badge}</span>'
            f'<span style="display:flex;gap:4px;">{_dots}</span></div>'
            + (f'<div style="font-size:21px;font-weight:800;color:#0f172a;margin-top:6px;">{_icon} {v["title"]}</div>'
               f'<div style="font-size:18px;color:#334155;line-height:1.6;margin-top:2px;">{v["text"]}</div>'
               if v['mode'] == 'tour' else
               f'<div style="font-size:17px;font-weight:700;color:#475569;margin-top:6px;">{v["title"]}</div>'
               f'<div style="font-size:21px;font-weight:700;color:{_col};line-height:1.45;margin-top:2px;">'
               f'{_icon} {"ทำสำเร็จ : " if _ok else ""}{v["text"]}</div>')
            + ('<div style="font-size:15px;color:#64748b;margin-top:4px;">'
               'ทำตามข้อความด้านบนก่อน แล้วปุ่มไปขั้นถัดไปจะขึ้นมาตรงนี้</div>'
               if v['mode'] in ('do', 'goto') else '')
            + '</div>',
            unsafe_allow_html=True)
        if v['next']:
            if st.button(v['next'], key=f"tut_next_{page_key}", type='primary', width='stretch'):
                if _tour and _ti < len(_TUT_TOUR) - 1:
                    ss['_tut_tour'] = _ti + 1
                elif _sub:
                    ss['_tut_sub'] = (step, _si + 1)
                else:
                    ss['_tut_step'] = step + 1
                _rerun_board()
        _c1, _c2, _c3, _c4 = st.columns([1, 1.2, 1, 0.8])
        with _c1:
            if _tour:
                if _ti > 0 and st.button("ย้อนกลับ", key=f"tut_back_{page_key}"):
                    ss['_tut_tour'] = _ti - 1
                    _rerun_board()
            elif _sub and _si > 0:
                if st.button("ย้อนกลับ", key=f"tut_subback_{page_key}"):
                    ss['_tut_sub'] = (step, _si - 1)
                    _rerun_board()
            elif step <= _TUT_N and st.button("ข้ามขั้นนี้", key=f"tut_skip_{page_key}",
                                              help="ข้ามไปขั้นถัดไปโดยไม่ต้องทำขั้นนี้"):
                ss['_tut_step'] = step + 1
                _rerun_board()
        with _c3:
            if _tour and st.button("ข้ามการแนะนำ", key=f"tut_skiptour_{page_key}",
                                   help="ไปที่การฝึกกดขั้นที่ 1 เลย"):
                ss['_tut_step'] = 1
                _rerun_board()
        with _c2:
            if st.button("ปิดโหมดสอน", key=f"tut_off_{page_key}",
                         help="ซ่อนการ์ดนี้ เปิดใหม่ได้จากปุ่ม ⋯ มุมขวาบนของหน้า ตารางผ่าตัด"):
                ss['_tut_on'] = False
                _rerun_board()
        import json as _json
        import streamlit.components.v1 as _stc
        _stc.html(_TUT_JS.replace('__CFG__', _json.dumps(
            {'k': f'{step}-{_ti if _tour else _si}-{v["mode"]}-{page_key}', 'tab': v['tab'], 'btn': v['btn'],
             'head': v.get('head', ''), 'tabs': v.get('tabs', 0),
             'pick': {'เสร็จ': 'ไปห้องรับ-ส่ง', '⋯': 'ปิดโหมดสาธิต'}.get(v['btn'], '')},
            ensure_ascii=False)), height=0)
    if page_key == 'board' and v['row']:
        return _tut_case(cases, v['row']), ''
    return None, ''


def _render_tryout_intro():
    """🧪 คำอธิบายการทดลองใช้เครื่องมือวิจัย (try out) บนหน้าว่างของแอป DEMO
    📄 15 พ.ย. 2026 (มุกกี้สั่ง): ข้อความยกมาจากชุดเอกสาร try out คำต่อคำ
       (หน้า "ข้อมูลประกอบคำชี้แจง" + "ใบขั้นตอนทดลองใช้") : แก้เอกสารเมื่อไรต้องแก้ที่นี่ด้วย"""
    _secs = [
        ('1. ระบบ OR Flow ทำงานอย่างไร เพื่ออะไร', [
            'ระบบ OR Flow เป็นกระดานติดตามผู้ป่วยบนจอคอมพิวเตอร์ ใช้แทนกระดานไวท์บอร์ดของห้องผ่าตัด ทุกจอเห็นข้อมูลชุดเดียวกัน เมื่อกดปุ่มที่เครื่องหนึ่ง จออื่นจะเปลี่ยนตาม',
            'ผู้ป่วยแต่ละรายผ่าน 4 ขั้น คือ มาถึงห้องรับ-ส่ง (กด รับเข้า) เข้าห้องผ่าตัด (กด เข้าห้อง) ผ่าเสร็จไปห้องรับ-ส่งหรือห้องพักฟื้น (กด เสร็จ) และกลับตึก (กด จำหน่าย)',
            'ระบบมีแบบจำลอง AI ทำนายว่าแต่ละเคสจะใช้ห้องผ่าตัดกี่นาที โดยเรียนรู้จากข้อมูลการผ่าตัดจริงของโรงพยาบาล บอกทั้งเวลาที่น่าจะใช้และช่วงเวลาที่เป็นไปได้ ซึ่งพยาบาลแก้ตัวเลขได้เสมอ',
            'เป้าหมายคือให้ทีมรู้ล่วงหน้าว่าห้องจะว่างเมื่อไร ตามผู้ป่วยรายถัดไปได้ทันเวลา ลดการรอหน้าห้องผ่าตัด และช่วยหัวหน้าเวรวางแผนห้องและบุคลากร',
        ]),
        ('2. การทดลองใช้เครื่องมือวิจัย (try out) อยู่ขั้นตอนไหนของงานวิจัย', [
            'ระยะที่ 1 (เสร็จแล้ว) พัฒนาแบบจำลองทำนายเวลาผ่าตัดจากข้อมูลย้อนหลัง พัฒนาระบบ OR Flow และให้ผู้ทรงคุณวุฒิตรวจคู่มือและแบบสอบถาม',
            'ขั้นตอนนี้ (ท่านอยู่ตรงนี้) ทดลองใช้แบบสอบถามกับพยาบาลห้องผ่าตัด 10 คนที่ไม่ใช่ผู้ร่วมวิจัย เพื่อตรวจว่าแบบสอบถามให้คำตอบที่สอดคล้องกันและเชื่อถือได้ ก่อนนำไปใช้จริง',
            'ระยะที่ 2 (ขั้นต่อไป) พยาบาลห้องผ่าตัดศัลยกรรมทั่วไป 20 คนใช้ระบบในงานจริงประมาณ 1 เดือน แล้วตอบแบบสอบถามชุดเดียวกัน และร่วมสนทนากลุ่ม',
        ]),
        ('3. แบบสอบถาม SUS วัดอะไร', [
            'SUS (System Usability Scale) เป็นแบบสอบถามมาตรฐาน 10 ข้อ วัดความง่ายในการใช้งานระบบโดยรวมตามความรู้สึกของผู้ใช้ เช่น ใช้ง่ายไหม ต้องเรียนรู้มากไหม มั่นใจขณะใช้ไหม และอยากใช้บ่อยไหม',
            'แต่ละข้อให้คะแนน 1 (ไม่เห็นด้วยอย่างยิ่ง) ถึง 5 (เห็นด้วยอย่างยิ่ง)',
            'ข้อความมีทั้งเชิงบวกและเชิงลบสลับกันโดยตั้งใจ โปรดอ่านทีละข้อแล้วตอบตามความรู้สึกแรก ถ้าไม่แน่ใจให้เลือก 3',
            'ไม่ได้วัดความรู้หรือความสามารถในการใช้คอมพิวเตอร์ของผู้ตอบ',
        ]),
        # ข้อ 4 (ส่วนอื่นของระบบที่ไม่ได้ให้ทดลอง) มีในเอกสาร Word เท่านั้น : มุกกี้สั่งเอาออกจากหน้าจอ 15 พ.ย. 2026
    ]
    _steps = TRYOUT_STEPS
    _sec_html = ''.join(
        f'<div style="font-size:17px;font-weight:700;color:#0f172a;margin:12px 0 2px;">{h}</div>'
        + ''.join(f'<div style="font-size:16px;color:#334155;line-height:1.6;padding-left:14px;'
                  f'text-indent:-14px;">• {t}</div>' for t in b)
        for h, b in _secs)
    _rows = ''.join(
        f'<div style="display:flex;gap:12px;align-items:flex-start;padding:8px 0;'
        f'border-top:1px solid #eef2f6;">'
        f'<span style="flex:none;width:30px;height:30px;border-radius:50%;background:#0f172a;'
        f'color:#fff;font-weight:700;font-size:16px;display:flex;align-items:center;'
        f'justify-content:center;">{n}</span>'
        f'<span style="line-height:1.45;"><b style="color:#0f172a;font-size:17px;">{t}</b><br>'
        f'<span style="color:#475569;font-size:16px;">{d}</span></span></div>'
        for n, t, d in _steps)
    st.markdown(
        '<div style="border:1px solid #e2e8f0;border-radius:12px;padding:18px 22px;'
        'background:#fff;max-width:900px;">'
        '<div style="font-size:22px;font-weight:700;color:#0f172a;">'
        'ยินดีต้อนรับสู่การทดลองใช้เครื่องมือวิจัย (try out)</div>'
        '<div style="font-size:16px;color:#64748b;margin:2px 0 4px;">' + 'ข้อมูลประกอบคำชี้แจง: รู้จักระบบ OR Flow และการทดลองใช้ครั้งนี้' + '</div>'
        + _sec_html +
        '<div style="font-size:18px;font-weight:700;color:#0f172a;margin:14px 0 2px;">'
        'ขั้นตอนทดลองใช้ (ประมาณ 15 นาที)</div>'
        + _rows +
        '<div style="margin-top:12px;padding:10px 14px;border-radius:8px;background:#f1f5f9;'
        'font-size:16px;color:#0f172a;">เริ่มได้เลย : กดปุ่ม <b>เปิดโหมดสาธิต</b> มุมขวาบน '
        'ระบบจะโหลดเคสสมมติขึ้นมาแทนหน้านี้ พร้อมแถบสีน้ำเงิน <b>โหมดสอนการใช้</b> '
        'ที่บอกขั้นตอนทีละขั้นและชี้แถวที่ต้องกด<br>' + 'เมื่อทำครบทั้ง 7 ขั้นตอนแล้ว โปรดตอบแบบสอบถาม SUS ที่ผู้วิจัยแจกให้ โดยประเมินจากความรู้สึกต่อระบบที่เพิ่งทดลองใช้ ไม่มีคำตอบถูกหรือผิด' + '</div>'
        '</div>',
        unsafe_allow_html=True)


# 🎬 21 พ.ย. 2026 (มุกกี้สั่ง): วิดีโอสาธิตการใช้ 4 ขั้นแบบ pixel art
#    24 พ.ย. 2026 (มุกกี้สั่ง): เปลี่ยนไฟล์เป็นรุ่นฉากห้องรับ-ส่ง (ไฟล์ชื่อเดิม เขียนทับ)
#    ตัวละครและการ์ดเป็นของสมมุติทั้งหมด ไม่มีข้อมูลผู้ป่วยจริง (เข้า git ได้)
#    วางไว้ 2 จุด : แท็บ วิธีใช้บอร์ด และหน้าบอร์ดว่างของระบบจริง
_DEMO_VIDEO = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                            'assets', 'or_flow_demo.mp4')


def _render_demo_video(caption=True):
    """แสดงวิดีโอสาธิต · ไม่มีไฟล์หรือเล่นไม่ได้ = ข้ามเงียบ ไม่ให้หน้าพัง"""
    if not _os.path.exists(_DEMO_VIDEO):
        return
    try:
        st.video(_DEMO_VIDEO)
        if caption:
            st.caption("วิดีโอสาธิตการใช้ OR Flow ใน 4 ขั้น : 24 วินาที")
    except Exception as _ex:
        print(f"[demo_video] แสดงไม่ได้ (ข้าม): {_ex}")


# 🎬 24 พ.ย. 2026 (มุกกี้สั่ง): แท็บ วิธีใช้บอร์ด มีวิดีโอ 3 เรื่อง เลือกดูจากแท็บย่อย
#    (หน้าบอร์ดว่างยังใช้ _render_demo_video เรื่องเดียวเหมือนเดิม)
_HELP_VIDEOS = (
    ("OR Flow คืออะไร", 'or_flow_explainer.mp4', "วิดีโออธิบายระบบ OR Flow : 1 นาที 9 วินาที"),
    ("วิธีใช้ 4 ขั้น", 'or_flow_demo.mp4', "วิดีโอสาธิตการใช้ OR Flow ใน 4 ขั้น : 24 วินาที"),
    ("ปุ่มดินสอ", 'or_flow_pencil.mp4', "วิดีโอสอนปุ่มในดินสอ : 26 วินาที"),
)


def _render_help_videos():
    """วิดีโอ 3 เรื่องในแท็บ วิธีใช้บอร์ด · ไฟล์ไหนไม่มี = ข้ามเรื่องนั้น ไม่ให้หน้าพัง"""
    _dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'assets')
    _have = [(t, _os.path.join(_dir, f), c) for t, f, c in _HELP_VIDEOS
             if _os.path.exists(_os.path.join(_dir, f))]
    if not _have:
        return
    try:
        for _tab, (_t, _path, _cap) in zip(st.tabs([h[0] for h in _have]), _have):
            with _tab:
                st.video(_path)
                st.caption(_cap)
    except Exception as _ex:
        print(f"[help_videos] แสดงไม่ได้ (ข้าม): {_ex}")


def page_or_board():
    """หน้า 📋 ตารางผ่าตัด — เนื้อบอร์ดทั้งหมดย้ายไปอยู่ใน _board_fragment
    (⚡ perf: กดปุ่ม/tick 30 วิ rerun เฉพาะก้อนบอร์ด ไม่ใช่ทั้งแอป)"""
    _board_fragment()


_BOARD_FRAGS = {}


def _board_fragment():
    """⏲️ 24 พ.ย. 2026 (มุกกี้สั่ง): รอบรีเฟรชเลือกได้ต่อเครื่อง (ui_theme.refresh_sec · หน้าตั้งค่า แท็บการแสดงผล)
    run_every ของ st.fragment ตั้งได้ตอนสร้างเท่านั้น → สร้าง fragment แยกต่อรอบที่เลือก แล้วเก็บไว้ใช้ซ้ำ"""
    try:
        from ui_theme import refresh_sec as _rs
        _sec = _rs()
    except Exception:
        _sec = 30
    _f = _BOARD_FRAGS.get(_sec)
    if _f is None:
        _f = _BOARD_FRAGS[_sec] = _fragment(run_every=_sec)(_board_body)
    _f()


def _board_body():
    from main_or_db import div_name
    from room_config import room_label
    import time as _tmod

    # 🛡️ 2 ส.ค. 2026: fragment รันอิสระจาก main() ได้ (auto-rerun 30 วิ /
    #    reconnect หลัง reboot) — init เองกัน session ไม่มี patient_cases
    #    (idempotent: มี key แล้ว = ไม่ทำอะไร)
    from main_or_core import init_session_state as _iss
    _iss()
    _flush_toast()   # 🎨 โชว์ toast ที่ฝากไว้จากปุ่มรอบก่อน (ทุก instance)
    _flush_sound()   # 🔊 เล่นเสียงที่ฝากไว้จากปุ่มรอบก่อน (demo+production)

    # 🟢 heartbeat แถบ "ใครออนไลน์" — เกาะไปกับ tick 30 วิของ fragment
    #    (เครื่องที่เปิดบอร์ดทิ้งไว้เฉย ๆ ไม่มี full run จึงต้องเต้นที่นี่)
    try:
        from presence import beat as _presence_beat
        _presence_beat()
    except Exception:
        pass

    # 🖥️ instance นี้เป็นแอป DEMO ไหม — ใช้ตัดสินตลอดทั้ง fragment:
    #    demo instance = โหมดสาธิตซิงก์ขึ้นบอร์ดกลาง (schema demo) เต็มรูปแบบ
    #    จอญาติ/จอห้อง demo จึงเห็นเคสสาธิตเหมือนใช้งานจริงทุกจอ
    try:
        _is_demo_instance = str(st.secrets.get('instance_mode', '')).lower() == 'demo'
    except Exception:
        _is_demo_instance = False

    def _rid(c):
        """หมายเลขห้องจริง (90-97) หรือ None ถ้าไม่ระบุ/placeholder"""
        try:
            r = int(float(c.get('room')))
        except (TypeError, ValueError):
            return None
        return r if r and r != 1 else None

    def _loc(c):
        r = _rid(c)
        return room_label(r) if r else div_name(c.get('division', ''))

    def _tlabel(c):
        if c.get('is_tf'):
            return 'TF'
        return f'{c.get("sched_hour",8):02d}:{c.get("sched_min",0):02d}'

    cases = st.session_state.patient_cases

    # 🖥️ บอร์ดกลาง (shared ผ่าน DB) + auto-refresh ทุก ~30 วิ
    # ทุกเครื่อง/ผู้บริหารดึงสถานะล่าสุดเมื่อ: เปิดครั้งแรก · กด 🔄 · ครบรอบ refresh
    # ไม่ดึงตอน "เพิ่งกดปุ่มบนเครื่องตัวเอง" (กันทับการเปลี่ยนที่ยังไม่ได้ save)
    # 🖥️ แอป DEMO: ซิงก์บอร์ดกลางแม้เปิดสาธิตอยู่ (หลายจอเห็นชุดเดียวกัน)
    if _is_demo_instance or not st.session_state.get('_or_demo'):
        # 🕛 M-10: ข้ามเที่ยงคืน → ล้างเคส "เมื่อวาน" + บังคับดึงบอร์ดของ "วันนี้"
        #          (กันเคสเก่าถูกเซฟทับด้วย key วันใหม่ → เช้ามาเห็นเคสเมื่อวานปนบอร์ด)
        _today_iso = _now().date().isoformat()
        if st.session_state.get('_board_last_date') not in (None, _today_iso):
            st.session_state.patient_cases = []
            cases = []
            st.session_state['_board_dirty'] = False
            st.session_state['_board_dirty_ids'] = set()
            st.session_state['_board_base_version'] = 0
            st.session_state['_board_force_pull'] = True
            st.session_state['_board_restored'] = False
            st.session_state['_board_was_restored'] = False
            # 🖥️ demo (3 ส.ค. 2026): ข้ามเที่ยงคืน → ปิดสวิตช์สาธิตให้ด้วย
            #    จบวงจรเหมือนระบบจริง (บอร์ดว่างรอวันใหม่ ไม่ค้างสวิตช์เปิดกำกวม)
            if _is_demo_instance and st.session_state.get('_or_demo'):
                st.session_state['_or_demo'] = False
        st.session_state['_board_last_date'] = _today_iso
        if _HAS_FRAGMENT:
            # ⏲️ fragment run_every=30 คือ "tick" ในตัว — ครบ ~25 วิจาก pull ล่าสุด
            #    ให้ดึงบอร์ดกลางรอบใหม่ (แทน streamlit_autorefresh ที่ rerun ทั้งแอป)
            _last_pull = float(st.session_state.get('_board_last_pull') or 0.0)
            if _tmod.monotonic() - _last_pull >= 25.0:
                st.session_state['_board_force_pull'] = True
        else:
            try:    # fallback: streamlit เก่า (<1.37) — พฤติกรรมเดิมทุกอย่าง
                from streamlit_autorefresh import st_autorefresh
                try:
                    from ui_theme import refresh_sec as _rs2
                    _iv = _rs2() * 1000
                except Exception:
                    _iv = 30000
                _tick = st_autorefresh(interval=_iv, key='_board_live')
                if _tick != st.session_state.get('_board_tick_seen'):
                    st.session_state['_board_tick_seen'] = _tick
                    st.session_state['_board_force_pull'] = True
            except Exception:
                pass
        # ✏️ 2 ส.ค. 2026 (มุคกี้สั่ง): มีร่างแก้เวลาใน ✏️ ที่ยังไม่เซฟบนเครื่องนี้
        #    → เลื่อนการดึงบอร์ดกลางของรอบ tick นั้น (กัน pull มาสลับ/รีเซ็ต
        #    กลางมือพิมพ์) · per-session — เครื่องอื่น tick ปกติไม่กระทบ
        #    เพดาน 4 รอบ (~2 นาที): พิมพ์ค้างแล้วเดินหนี = กลับมาดึงตามปกติ
        #    กด 🔄 เอง (_board_user_pull) = ดึงเสมอ ไม่ถูกเลื่อน
        def _editing_in_progress():
            try:
                from tracking_board import widget_keys as _wk   # 🔑 คีย์ชุดเดียวกับบอร์ด
                _wkm = _wk(cases)
                for _i, _c in enumerate(cases):
                    _v = st.session_state.get(f'tb_ov_{_wkm.get(_i, _i)}')
                    if _v is None:
                        continue
                    _e = (_c.get('effective_min') or _c.get('ai_predicted_min')
                          or _c.get('predicted_min') or 30)
                    if int(_v) != int(_e):
                        return True
            except Exception:
                pass
            return False

        _editing = _editing_in_progress()
        _user_pull = st.session_state.pop('_board_user_pull', False)
        _pull = st.session_state.pop('_board_force_pull', False)
        if not _editing:
            st.session_state['_edit_skip_n'] = 0
        elif _pull and not _user_pull:
            _n = int(st.session_state.get('_edit_skip_n', 0)) + 1
            st.session_state['_edit_skip_n'] = _n
            if _n <= 4:
                _pull = False       # เลื่อนรอบนี้ — tick ถัดไปตั้งธงใหม่เอง
        if not cases and not st.session_state.get('_board_restored'):
            _pull = True
        st.session_state['_board_restored'] = True
        # 🚫 CR-2: ถ้าเครื่องนี้เพิ่งแก้แต่ยังไม่ได้เซฟ → อย่าดึงทับ (กันงานตัวเองหาย)
        #         เซฟท้ายหน้าจะ merge ขึ้น DB เอง แล้วรอบหน้าค่อยดึงผลรวมกลับมา
        if _pull and not st.session_state.get('_board_dirty'):
            _shared = _load_board_snapshot()
            st.session_state['_board_last_pull'] = _tmod.monotonic()
            # 🎨 demo: เวลานาฬิกาสำหรับป้าย "อัปเดตล่าสุด HH:MM:SS" (Doherty)
            st.session_state['_board_last_pull_wall'] = _now().strftime('%H:%M:%S')
            if _shared is not None:
                st.session_state.patient_cases = _shared
                cases = _shared
                st.session_state['_board_was_restored'] = True
                # 🎬 12 ส.ค. 2026 (มุคกี้แจ้ง): ล็อกอินใหม่แล้วปุ่มขึ้น "เปิดโหมด
                #    สาธิต" ทั้งที่เปิดค้างอยู่ — เพราะธงอยู่แค่ใน session_state
                #    แต่เคสสาธิตอยู่บนบอร์ดกลาง · กดปุ่มนั้นจะโหลดชุดจำลองใหม่
                #    ทับสิ่งที่เพิ่งกดเล่นไปทั้งหมด → กู้ธงจากเนื้อบอร์ดที่ดึงมา
                #    ⚠️ ตั้ง True อย่างเดียว ห้ามตั้ง False อัตโนมัติ:
                #    การปิดสาธิตจะล้างบอร์ดกลาง ต้องมาจากคนกดปุ่มเท่านั้น
                _sync_demo_flag_from_board(_shared, _is_demo_instance)
                # 🎬 ชุดสาธิตค้างเกิน 60 นาที (ไม่มีใครกดปุ่มเลย) = เลิกใช้แล้ว →
                #    สร้างชุดใหม่อิงเวลาปัจจุบัน ไม่งั้นเคสที่ยังผ่าอยู่จะเลยเวลา
                #    ทำนายไปไกลจนบอร์ดแดงยกแถว · ผู้ทรงเปิดตอนไหนก็ได้ภาพที่ถูก
                if _should_refresh_demo_board(
                        _shared, _is_demo_instance,
                        st.session_state.get('_snap_saved_at'), _now()):
                    _fresh = _or_board_demo()
                    if _fresh:
                        st.session_state.patient_cases = _fresh
                        cases = _fresh
                        st.session_state['_or_demo'] = True
                        # ชุดใหม่ทั้งกระดาน = เขียนทับตรง ๆ (base_version เพิ่ง sync
                        # จาก _load_board_snapshot → ไม่เข้าเส้น merge ราย-เคส)
                        st.session_state['_board_dirty_ids'] = set()
                        _save_board_snapshot(_fresh)
                        # ฝากข้อความตรง ๆ ไม่ผ่าน _toast_ok — เลี่ยงเสียง "กดสำเร็จ"
                        # ทั้งที่ไม่มีใครกดปุ่ม (อยู่ใน _is_demo_instance อยู่แล้ว)
                        st.session_state['_pending_toast'] = (
                            "รีเฟรชชุดสาธิตใหม่แล้ว 🎬 (ค้างเกิน 1 ชม.)")
            elif not cases:
                # 🗓️ 7 พ.ย. 2026 (มุกกี้สั่ง): ยังไม่มีบอร์ดของวันนี้ แต่มีตารางที่เตรียมไว้
                #    จากแท็บ "จัดคิวพรุ่งนี้" → ย้ายเข้าบอร์ดครั้งเดียว (ธง promoted กันซ้ำ)
                try:
                    from tomorrow_plan import promote_plan_if_needed
                    _plan_cases = promote_plan_if_needed(_now().date().isoformat())
                except Exception as _plx:
                    print(f"[day_plan] ย้ายตารางที่เตรียมไว้ไม่สำเร็จ: {_plx}")
                    _plan_cases = None
                if _plan_cases:
                    st.session_state.patient_cases = _plan_cases
                    cases = _plan_cases
                    # 🌱 23 พ.ย. 2026 (มุกกี้สั่ง): ตารางที่อัปโหลดล่วงหน้ากลายเป็นบอร์ดของวันนี้
                    #    → สร้างแถวข้อมูลวิจัยของวันนี้ทันที (ธง promoted กันทำซ้ำ และ seed ข้ามแถวที่มีแล้ว)
                    try:
                        from research_log import seed_cases as _seed_rl
                        _seed_rl(_plan_cases)
                    except Exception as _sx:
                        print(f"[research_log] seed ตอนย้ายแผนไม่สำเร็จ (ข้าม): {_sx}")
                    st.session_state['_board_dirty'] = True
                    st.session_state['_board_dirty_ids'] = set()
                    st.session_state['_pending_toast'] = (
                        f"โหลดตารางที่เตรียมไว้ {len(_plan_cases)} เคสแล้ว")
    _dbfail = st.session_state.get('_board_db_fail', 0)
    if cases and _dbfail > 0:
        # 🔌 M-09: เซฟขึ้น DB กลางล้มเหลว → บอกตรง ๆ ว่าออฟไลน์ (ไม่โกหกว่า "ซิงก์แล้ว")
        # 11 ส.ค. 2026 (ตรวจระบบ ข้อ 6): เดิมรอพลาด 3 ครั้งค่อยเตือน =
        # พยาบาลกดปุ่มไปแล้ว 2 ครั้งโดยเชื่อว่าบันทึกแล้ว → เตือนตั้งแต่ครั้งแรก
        # และบอก "สิ่งที่ต้องทำตอนนี้" เพราะไฟล์สำรองในเครื่องหายได้ทุกเมื่อบน cloud
        st.error(
            f"⛔ บอร์ดกลางออฟไลน์ (บันทึกไม่ขึ้นเซิร์ฟเวอร์ {_dbfail} ครั้งติด)\n\n"
            "เครื่องอื่นยังไม่เห็นสิ่งที่กดจากเครื่องนี้ : "
            "**จดเวลาที่กดไว้ในกระดาษก่อน** แล้วกด 🔄 รีเฟรช "
            "ถ้ายังไม่หายใน 5 นาที แจ้งผู้วิจัย (Mukky)")
    _mnotice = st.session_state.pop('_board_merge_notice', 0)
    if _mnotice:
        # 🚦 CR-3: เครื่องนี้ถือหน้าจอเก่า แล้วเพิ่งพยายามเขียนทับของใหม่กว่า
        st.warning(
            f"🔄 มี {_mnotice} เคสที่เครื่องอื่นกดไปก่อนแล้ว : "
            "ระบบคงสถานะล่าสุดไว้ (ไม่ดึงกลับ) ส่วนที่แก้ไว้ยังอยู่ครบ · "
            "กด 🔄 รีเฟรช เพื่อดูของล่าสุด")
    # (เอา caption "บอร์ดกลาง — ซิงก์ทุกเครื่อง" ออกเพื่อเพิ่มพื้นที่ — สถานะซิงก์โชว์เป็นชิปบนหัวแล้ว)

    # (วันที่/เวลาปรับล่าสุด ย้ายไปเป็นชิปบนแถบหัวแล้ว — board เริ่มที่แถวควบคุมเลย)

    # ---------- แถวควบคุม: Demo Mode + ปุ่มรีเฟรช (มุมขวา) ----------
    # 🧹 ชั้น A: ตัดสินก่อนวางคอลัมน์ — แถวควบคุมให้ปุ่มแคบลง ข้อความอยู่ตรงกลาง
    try:
        from ui_theme import compact_ui as _compact_ui_fn
        _compact = _compact_ui_fn()
    except Exception:
        _compact = False
    # 🚪 โหมดจอประจำห้อง: ไม่มีสวิตช์สาธิต (กันจอห้องเผลอสลับบอร์ดทั้งตึกเป็นสาธิต)
    _room_scope_board = (st.session_state.get('room_scope')
                         if st.session_state.get('role') == 'room' else None)
    # 🧹 7 พ.ย. 2026 (มุกกี้สั่ง ตาม wireframe): แอป DEMO หัวบอร์ดเหลือ วันที่ + เวลาอัปเดต
    #    เครื่องมือที่ใช้วันละครั้ง (อัปโหลด เพิ่มเคส วิธีใช้ ปิดโหมดสาธิต) ย้ายเข้าเมนู ⋯
    # 🚀 20 พ.ย. 2026 (มุกกี้สั่ง): หัวบอร์ดแบบนี้ใช้กับระบบจริงด้วย (ui_theme.tryout_ui)
    #    ระบบจริงไม่มีปุ่มโหมดสาธิตและโหมดสอน : บังคับ _demo_on = False เหมือนเดิม
    try:
        from ui_theme import tryout_ui as _tryout_ui_fn
        _tryout = _tryout_ui_fn()
    except Exception:
        _tryout = True
    _mini_hdr = bool(_tryout and _compact and not _room_scope_board)
    _more_tools = None
    if _mini_hdr:
        _demo_on = bool(st.session_state.get('_or_demo')) if _is_demo_instance else False
        _confirm = (st.session_state.get('_demo_switch_confirm')
                    if _is_demo_instance else None)
        _hl, _hb, _hm = st.columns([6, 1.7, 0.55], vertical_alignment="center")
        with _hl:
            try:
                from tomorrow_plan import _th_date as _thd
                _dtxt = _thd(_now().date())
            except Exception:
                _dtxt = _now().strftime('%d/%m/%Y')
            _sync = st.session_state.get('_board_last_pull_wall') or ''
            _sub = ' · '.join(x for x in (f'อัปเดต {_sync}' if _sync else '',
                                          'สาธิต ไม่บันทึกจริง' if _demo_on else '') if x)
            st.markdown(
                f'<div style="line-height:1.3;"><div style="font-size:22px;font-weight:700;'
                f'color:#0f172a;">{_dtxt}</div>'
                f'<div style="font-size:14px;color:#94a3b8;">{_sub}</div></div>',
                unsafe_allow_html=True)
        if not _is_demo_instance:
            # 🔒 ระบบจริง: ไม่มีปุ่มโหมดสาธิตและปุ่มโหมดสอน
            #    (23 พ.ย. 2026 มุกกี้สั่ง: ถอดปุ่ม 🎓 เปิดโหมดสอนการใช้ ออกจากระบบจริง เหลือเฉพาะแอป DEMO)
            pass
        elif _confirm in ('on', 'off'):
            _demo_on = _render_demo_switch_confirm(_confirm, _demo_on)
        elif not _demo_on:
            with _hb:
                if st.button("เปิดโหมดสาธิต", key="orboard_demo_on", width='stretch',
                             help="เปิดแล้วจะมีเคสสาธิตพร้อมใช้งาน "
                                  "กดปุ่มต่าง ๆ ได้เหมือนระบบจริง"):
                    _demo_on = _demo_switch_pressed('on', _demo_on)
        elif not st.session_state.get('_tut_on', False):
            # 🎓 16 พ.ย. 2026 รอบ 7 (มุกกี้สั่ง): ปุ่มเปิดโหมดสอนอยู่บนหัวบอร์ดเลย ไม่ต้องเข้าเมนู ⋯
            #    ขึ้นเฉพาะตอนเปิดโหมดสาธิตอยู่และยังไม่ได้เปิดโหมดสอน (ช่องเดียวกับปุ่ม เปิดโหมดสาธิต)
            with _hb:
                if st.button("🎓 เปิดโหมดสอนการใช้", key="orboard_tut_on_hdr", width='stretch',
                             help="ระบบจะแนะนำหน้าจอ แล้วพาฝึกกดทีละขั้น"):
                    st.session_state['_tut_on'] = True
                    _rerun_board()
        with _hm:
            try:
                _more_tools = st.popover("⋯", help=("เครื่องมือ : อัปโหลดตาราง เพิ่มเคส "
                                                    "วิธีใช้ ปิดโหมดสาธิต"
                                                    if _is_demo_instance else
                                                    "เครื่องมือ : อัปโหลดตาราง เพิ่มเคส "
                                                    "วิธีใช้"), width='stretch')
            except TypeError:
                _more_tools = st.popover("⋯")
        if _demo_on and _confirm not in ('on', 'off'):
            with _more_tools:
                if st.button("ปิดโหมดสาธิต", key="orboard_demo_off", width='stretch',
                             help="ปิดแล้วเคสสาธิตทั้งหมดจะถูกล้างออกจากบอร์ด"):
                    _demo_on = _demo_switch_pressed('off', _demo_on)
                # 🎓 16 พ.ย. 2026: เปิดแถบโหมดสอนการใช้คืน หลังกด ปิดโหมดสอน
                if st.session_state.get('_tut_on', False) is not True:
                    if st.button("เปิดโหมดสอนการใช้", key="orboard_tut_on", width='stretch',
                                 help="แสดงแถบบอกขั้นตอนทดลองใช้ทีละขั้นอีกครั้ง"):
                        st.session_state['_tut_on'] = True
                        _rerun_board()
                st.markdown("---")
    _ctl_l, _ctl_warn, _ctl_r = ((None, None, None) if _mini_hdr else
                                 st.columns([1.3, 4, 0.01] if _compact else [3, 1.5, 1],
                                            vertical_alignment="center"))
    with (_nullctx() if _mini_hdr else _ctl_r):
        # 🧹 ชั้น A: ปุ่มรีเฟรชอยู่แถวแท็บแล้ว (main_or_app: hdr_refresh) ไม่วางซ้ำ
        if (not _compact) and st.button("🔄 รีเฟรช", key="orboard_refresh", width='stretch',
                     type='primary',
                     help="ดึงสถานะล่าสุดจากบอร์ดกลาง (เห็นที่เครื่องอื่นกด)"):
            st.session_state['_board_force_pull'] = True   # บังคับดึงจาก DB กลาง
            st.session_state['_board_user_pull'] = True    # ✋ คนสั่งเอง — ห้ามถูกเลื่อน
            _rerun_board()
    with (_nullctx() if _mini_hdr else _ctl_warn):
        # ⚠️ ป้าย "อย่ากด F5" บนจอ: คู่มือ 1.5 สอนกติกานี้ในเล่มอยู่แล้ว ป้ายบนจอ
        #    กินที่แถวควบคุมทุกวัน → ชั้น A ถอดออก (ปุ่มรีเฟรชมี tooltip อยู่แล้ว)
        if not _compact:
            st.markdown("<div style=\x27text-align:right;color:#808495;font-size:var(--fs-meta);line-height:1.3;\x27>⚠️ อย่ากด F5 : ใช้ปุ่มนี้แทน</div>", unsafe_allow_html=True)
        # 🎨 demo: บอกเวลาซิงก์ล่าสุด — ช่องว่าง 30 วิ จะไม่ถูกอ่านว่า "ค้าง"
        if _is_demo_instance and (not _mini_hdr) and st.session_state.get('_board_last_pull_wall'):
            # 🧹 ชั้น A: ชิป "สาธิต · ไม่บันทึกจริง" รวมอยู่บรรทัดเดียวกับเวลาซิงก์
            #    (เดิมเป็นแถวของตัวเอง กินความสูงเพิ่มอีกแถว)
            _demo_note = (' · สาธิต ไม่บันทึกจริง'
                          if (_compact and st.session_state.get('_or_demo')) else '')
            st.markdown(
                f"<div style='text-align:right;color:#b6c2cf;font-size:var(--fs-meta);'>"
                f"อัปเดตล่าสุด {st.session_state['_board_last_pull_wall']}{_demo_note}</div>",
                unsafe_allow_html=True)
    # 🧪 2 ส.ค. 2026 (มุคกี้สั่ง): ปุ่ม 🎬 สาธิต แสดงเฉพาะ "ระบบ DEMO"
    #    (_is_demo_instance คำนวณไว้หัว fragment แล้ว) — production ซ่อนถาวร
    with (_nullctx() if _mini_hdr else _ctl_l):
        if _mini_hdr:
            pass                      # คำนวณ _demo_on ไว้ในหัวแบบ minimal แล้ว
        elif not _is_demo_instance:
            # 🔒 production: บังคับปิดสาธิตเสมอ (โค้ดถัดไปจะล้างเคสสาธิตค้างให้เอง)
            _demo_on = False
        elif _room_scope_board:
            _demo_on = bool(st.session_state.get('_or_demo'))
        else:
            # 🔘 4 ส.ค. 2026 (มุคกี้สั่ง): toggle เคยค้าง (widget-state cleanup
            #    ข้ามแท็บ ทำให้กดเปิด-ปิดไม่ติด) → เปลี่ยนเป็นปุ่มกดตรง ๆ
            #    ปุ่ม = stateless สั่งธง _or_demo ทันที ไม่มีสถานะ widget ให้ค้าง
            #    เห็นทีละปุ่มตามสถานะจริง (Hick's Law: ทางเลือกเดียว กดไม่พลาด)
            #    🛡️ 12 ส.ค. 2026 (มุคกี้สั่ง): ปุ่มนี้เขียนทับบอร์ดกลางที่ทุกจอ
            #    ใช้ร่วมกัน → ถ้ามีเครื่องอื่นออนไลน์อยู่ ขอยืนยันก่อนหนึ่งจังหวะ
            #    (ไม่มีใครออนไลน์ = กดผ่านเลย ไม่เพิ่มขั้นตอนให้คนใช้คนเดียว)
            _demo_on = bool(st.session_state.get('_or_demo'))
            _confirm = st.session_state.get('_demo_switch_confirm')
            if _confirm in ('on', 'off'):
                _demo_on = _render_demo_switch_confirm(_confirm, _demo_on)
            elif _demo_on:
                if st.button("⏹️ ปิดโหมดสาธิต", key="orboard_demo_off",
                             help="ปิดแล้วเคสสาธิตทั้งหมดจะถูกล้างออกจากบอร์ด"):
                    _demo_on = _demo_switch_pressed('off', _demo_on)
            else:
                if st.button("🎬 เปิดโหมดสาธิต", key="orboard_demo_on",
                             help="เปิดแล้วจะมีเคสสาธิตพร้อมใช้งาน "
                                  "กดปุ่มต่าง ๆ ได้เหมือนระบบจริง"):
                    _demo_on = _demo_switch_pressed('on', _demo_on)
    if _demo_on and not st.session_state.get('_or_demo'):
        st.session_state.patient_cases = _or_board_demo()
        st.session_state['_or_demo'] = True
        st.session_state['_tut_step'] = 0      # 🎓 ชุดสาธิตใหม่ = เริ่มโหมดสอนที่การแนะนำระบบ (ขั้น 0)
        st.session_state['_tut_tour'] = 0
        st.session_state['_tut_on'] = 'ask'    # 🙋 รอบ 3: ถามก่อนว่าจะเริ่มโหมดสอนหรือไม่
        if _is_demo_instance:
            # 🖥️ ดันเคสสาธิตขึ้นบอร์ดกลาง (schema demo) ทันที —
            #    จอญาติ/จอห้อง demo เห็นภายในรอบ refresh ถัดไป
            st.session_state['_board_dirty_ids'] = set()   # ชุดใหม่ทั้งกระดาน = overlay ทั้งหมด
            _save_board_snapshot(st.session_state.patient_cases)
        _rerun_board()
    if (not _demo_on) and st.session_state.get('_or_demo'):
        st.session_state.patient_cases = []
        st.session_state['_or_demo'] = False
        if _is_demo_instance:
            # 🖥️ ปิดสาธิต = ล้างบอร์ดกลาง demo ด้วย (จอญาติ/จอห้องกลับเป็นว่าง)
            try:
                from main_or_db import clear_board_state
                clear_board_state(_now().date().isoformat())
            except Exception as _cx:
                print(f"[demo] ล้างบอร์ดกลางล้มเหลว: {_cx}")
            try:
                _os.remove(_SNAPSHOT_PATH)   # กัน fallback ไฟล์ local คืนชีพเคสสาธิต
            except Exception:
                pass
            st.session_state['_board_base_version'] = 0
        _rerun_board()
    if st.session_state.get('_or_demo') and _compact:
        pass    # 🧹 ชั้น A: ข้อความสาธิตอยู่ในบรรทัดเวลาซิงก์แล้ว
    elif st.session_state.get('_or_demo'):
        # 🎬 โหมดสาธิต: UI เหมือนโหมดจริงทุกอย่าง — เหลือชิปจาง ๆ กันสับสนเท่านั้น
        st.markdown(
            '<div style="text-align:right;margin:-4px 0 2px;">'
            '<span style="font-size:var(--fs-meta);color:#b6c2cf;border:1px solid #eef2f6;'
            'border-radius:999px;padding:4px 14px;">สาธิต · ไม่บันทึกจริง</span></div>',
            unsafe_allow_html=True)
    else:
        # 🧪 มีเคสทดสอบ (อัปโหลดแบบติ๊กโหมดทดสอบ) ปนบนบอร์ด — เตือนจาง ๆ
        #    ให้ทุกเครื่องที่เปิดบอร์ดรู้ว่าไม่ใช่ผู้ป่วยจริง (เคสพวกนี้ไม่เขียน DB วิจัย)
        _n_test = sum(1 for _c in st.session_state.patient_cases if _c.get('_demo'))
        if _n_test:
            st.markdown(
                f'<div style="text-align:right;margin:-4px 0 2px;">'
                f'<span style="font-size:var(--fs-meta);color:#9a6700;border:1px solid #fdf3dd;'
                f'background:#fffcf3;border-radius:999px;padding:4px 14px;">'
                f'🧪 เคสทดสอบ {_n_test} เคสบนบอร์ด · ไม่บันทึกจริง · '
                f'ลบที่ ⚙️ ล้างกระดาน</span></div>',
                unsafe_allow_html=True)

    _demo_active = bool(st.session_state.get('_or_demo'))

    # ❓ วิธีใช้ (UX audit 3 ก.ค. 2026)
    def _board_help_md():
        _txt = (
            "แผนการไหลของผู้ป่วย (Patient work flow) เมื่อมารับการผ่าตัด\n\n"
            "1. ผู้ป่วยมาถึงห้องรับ-ส่ง → กด **รับเข้า**\n"
            # 🔁 30 พ.ย. 2026 (มุคกี้สั่ง): ข้อ 2 ให้ตรงกับปุ่มเข้าห้องรุ่น 29 พ.ย. (เลิกปุ่มห้องไม่ว่าง)
            "2. ผู้ป่วยเข้าห้องผ่าตัด → กด **เข้าห้อง** "
            "(ห้องยังมีเคสที่ลืมกดเสร็จ ระบบกดเสร็จเคสเดิมให้เอง)\n"
            "3. ผ่าเสร็จ → เลือกปลายทาง: **เสร็จ → รับ-ส่ง** หรือ **เสร็จ → พักฟื้น**\n"
            "4. ผู้ป่วยกลับตึก/กลับบ้าน → กด **จำหน่าย**\n\n"
            "- กดพลาด? ปุ่ม **↩️** ท้ายแถวย้อนกลับได้หนึ่งขั้น\n"
            "- **✏️** = แก้เวลาทำนายการใช้ห้องหรือย้ายห้อง ตัวเลข AI เป็นค่าประมาณ "
            "พยาบาลปรับเวลาได้เสมอ\n"
            "- หน้าจออัปเดตเองทุก 30 วินาที ปรับรอบได้ที่ ตั้งค่า : การแสดงผล · **ไม่ต้องกด F5** "
            "(อยากดึงข้อมูลทันทีกด 🔄 รีเฟรช มุมขวาบน)\n\n"
            "---\n"
            "**ตัวเลขใต้ค่าทำนาย อ่านอย่างไร**\n\n"
            "1. **จาก N เคส** — แบบจำลองทำนายโดยอ้างอิงเคสหัตถการใกล้เคียง"
            "จำนวนกี่เคสในข้อมูลที่ใช้พัฒนา (พ.ศ. 2565-2567) ยิ่งมากยิ่งหนักแน่น · "
            "*ไม่มีเคสใกล้เคียง* = ทำนายจากค่ากลาง ควรตรวจสอบและปรับด้วย ✏️\n"
            "2. **ช่วง 90%** (เช่น ช่วง 29–98 น.) — เคสลักษณะนี้ราว 9 ใน 10 เคส"
            "จะใช้เวลาจริงอยู่ในช่วงนี้ (คำนวณด้วยวิธี conformal prediction "
            "สอบเทียบกับเคสจริงปี 2567)\n"
            "   - *ช่วงแคบ* = เวลาค่อนข้างแน่นอน วางแผนต่อเคสได้มั่นใจ\n"
            "   - *ช่วงกว้าง* = เวลาแกว่งได้มาก ควรเผื่อเวลาและติดตามใกล้ชิด\n\n"
            "พยาบาลสามารถปรับเวลาทับค่าที่ AI ทำนายได้เสมอ (✏️) "
            "และระบบบันทึกทั้งสองค่าไว้เปรียบเทียบ")
        if _mini_hdr:
            # 🧹 ตารางแบบ minimal (DEMO): ปุ่มเปลี่ยนที่ → คำอธิบายต้องตรงกับจอ
            for _a, _b in (
                    ("ผ่าเสร็จ → เลือกปลายทาง: **เสร็จ → รับ-ส่ง** หรือ **เสร็จ → พักฟื้น**",
                     "ผ่าเสร็จ → กด **เสร็จ** ครั้งเดียว"),
                    ("ปุ่ม **↩️** ท้ายแถวย้อนกลับได้หนึ่งขั้น",
                     "กด **✏️** ท้ายแถว แล้วเลือก **ย้อนกลับ** ถอยกลับได้หนึ่งขั้น"),
                    ("- **✏️** = แก้เวลาทำนายการใช้ห้องหรือย้ายห้อง",
                     "- **✏️** ท้ายแถว = แก้เวลาทำนายการใช้ห้อง ย้ายห้อง หรือดู HN")):
                _txt = _txt.replace(_a, _b)
        _render_help_videos()
        st.markdown(_txt)

    # ---------- 🧰 เครื่องมือ — มุคกี้สั่ง 5 ส.ค. 2026: ยุบ 3 แถวเหลือแถวเดียว ----------
    #    (อัปโหลดใช้แค่ตอนเช้า · เพิ่มเคส/วิธีใช้นาน ๆ ครั้ง) คืนพื้นที่ให้ KPI เด่นขึ้น
    #    🚪 โหมดจอประจำห้อง: เหลือเฉพาะแท็บวิธีใช้ — อัปโหลด/เพิ่มเคส = งานจอรับ-ส่ง
    if _mini_hdr and _more_tools is not None:
        with _more_tools:
            _tb_up, _tb_add, _tb_help = st.tabs(
                ["อัปโหลดตารางวันนี้", "เพิ่มเคส", "วิธีใช้บอร์ด"])
            with _tb_up:
                render_csv_upload(bare=True)
            with _tb_add:
                _render_add_case_form(_demo_active)
            with _tb_help:
                _board_help_md()
    elif not _room_scope_board:
        with st.expander("🧰 เครื่องมือ : อัปโหลดตารางวันนี้ · เพิ่มเคส · วิธีใช้บอร์ด",
                         expanded=False):
            _tb_up, _tb_add, _tb_help = st.tabs(
                ["📤 อัปโหลดตารางวันนี้ (CSV/Excel)", "➕ เพิ่มเคส (Manual)",
                 "❓ วิธีใช้บอร์ด"])
            with _tb_up:
                render_csv_upload(bare=True)
            with _tb_add:
                _render_add_case_form(_demo_active)
            with _tb_help:
                _board_help_md()
    else:
        with st.expander("❓ วิธีใช้บอร์ดตารางผ่าตัด", expanded=False):
            _board_help_md()

    # ---------- empty state ----------
    if not cases:
        # 🧪 ข้อความหน้าว่างต่างกันตามบริบท — production ไม่พูดถึงโหมดสาธิตอีกต่อไป
        if _room_scope_board:
            st.info("ยังไม่มีเคสบนบอร์ดวันนี้ — รอจอห้องรับ-ส่งอัปโหลดตารางผ่าตัด "
                    "เคสจะขึ้นที่นี่อัตโนมัติ")
        elif _is_demo_instance and _mini_hdr:
            # 🧪 15 พ.ย. 2026 (มุกกี้สั่ง): หน้าว่างหลัง login = คำอธิบาย try out
            #    กดเปิดโหมดสาธิตแล้ว บอร์ดสาธิตขึ้นแทนที่หน้านี้เอง (มีเคสแล้วไม่เข้ากิ่งนี้)
            _render_tryout_intro()
        elif _is_demo_instance:
            st.info("ยังไม่มีเคสบนบอร์ดวันนี้\n\n"
                    "- อยากลองใช้ก่อน → กดปุ่ม **🎬 เปิดโหมดสาธิต** ด้านบน "
                    "(ข้อมูลตัวอย่าง ไม่บันทึกจริง)\n"
                    "- หรืออัปโหลดไฟล์ทดสอบที่ปุ่ม **⋯** มุมขวาบน "
                    "แท็บ อัปโหลดตารางวันนี้")
        elif _mini_hdr:
            # 🚀 20 พ.ย. 2026: ระบบจริงหัวบอร์ดแบบสั้น เครื่องมืออยู่ในปุ่ม ⋯ แล้ว
            st.info("ยังไม่มีเคสบนบอร์ดวันนี้\n\n"
                    "- อัปโหลดตารางจาก HIS ที่ปุ่ม **⋯** มุมขวาบน "
                    "แท็บ อัปโหลดตารางวันนี้ (ไฟล์ CSV จาก HIS)\n"
                    "- หรือเพิ่มเคสเองที่แท็บ **เพิ่มเคส**")
            _vc, _ = st.columns([1, 1])
            with _vc:
                _render_demo_video()
        else:
            st.info("ยังไม่มีเคสบนบอร์ดวันนี้\n\n"
                    "- อัปโหลดตารางจาก HIS ที่ **🧰 เครื่องมือ** ด้านบน "
                    "แท็บ 📤 อัปโหลดตารางวันนี้ (ไฟล์ CSV จาก HIS)\n"
                    "- หรือเพิ่มเคสเองที่แท็บ **➕ เพิ่มเคส (Manual)**")
            _vc, _ = st.columns([1, 1])
            with _vc:
                _render_demo_video()
        return

    # 🎓 16 พ.ย. 2026 (มุกกี้สั่ง): โหมดสอนการใช้ของแอป DEMO : แถบภารกิจเหนือบอร์ด
    #    อยู่ใน fragment เพื่อให้กดปุ่มบนบอร์ดแล้วแถบขยับขั้นทันที
    _tut_row, _tut_hint = (None, '')
    if _mini_hdr:      # 🎓 20 พ.ย. 2026: ระบบจริงมีโหมดสอนด้วย (render_tutorial แยกเส้นทางเอง)
        try:
            _tut_row, _tut_hint = render_tutorial('board', cases)
        except Exception as _tx:
            print(f"[tutorial] แสดงแถบโหมดสอนไม่สำเร็จ: {_tx}")

    # 🧹 29 พ.ย. 2026 (มุคกี้สั่ง): เสร็จแล้วค้างเกิน 3 ชม. → จำหน่ายเอง (fragment รันทุก 30 วิ)
    #    เคสที่เปลี่ยน mark dirty → เซฟขึ้นบอร์ดกลางท้ายฟังก์ชันตามทางปกติ · หลายเครื่องทำซ้ำได้ ผลเท่าเดิม
    try:
        for _c_ad in apply_auto_discharge(cases):
            _mark_board_dirty(_c_ad)
    except Exception as _adx:
        print(f"[auto_discharge] ข้าม: {_adx}")

    # ---------- counters ----------
    n_not = sum(1 for c in cases if c['status'] == 'not_arrived')
    n_hold = sum(1 for c in cases if c['status'] == 'holding_pre')
    n_inor = sum(1 for c in cases if c['status'] == 'in_or')
    n_post = sum(1 for c in cases if c['status'] in ('holding_post', 'recovery'))
    n_done = sum(1 for c in cases if c['status'] == 'discharged')

    # 🎨 KPI การ์ดใหญ่ (มุคกี้สั่ง 5 ส.ค. 2026): เลขเด่น อ่านข้ามห้องได้
    #    ป้ายสถานะใช้สีชุดเดียวกับชิปบนบอร์ด · ไม่มีไอคอน (เรนเดอร์ไม่เข้าชุด)
    _KPI = [('ยังไม่มา', n_not, '#64748b', '#f1f5f9'),
            ('รอผ่าตัด', n_hold, '#9a6700', '#fdf3dd'),
            ('ในห้องผ่าตัด', n_inor, '#0f6e56', '#e1f5ee'),
            ('รอจำหน่าย', n_post, '#1565c0', '#e3f0fb'),
            ('จำหน่าย', n_done, '#475569', '#eceff3')]
    # 🧹 ชั้น A: การ์ด KPI 5 ใบกินทั้งแถบก่อนถึงเคสแรก → ตัวเลขชุดเดียวกันย้ายไป
    #    เป็นชิปกรองแถวเดียวในบอร์ด (tracking_board: กดชิป = กรองสถานะ)
    #    (คู่มือพูดถึง "การ์ดตัวเลขสำคัญ" เฉพาะหน้าภาพรวมวันนี้ ไม่ใช่บอร์ด)
    if not _compact:
        st.markdown(
            '<div style="display:flex;gap:12px;margin:6px 0 12px;">'
            + ''.join(
                f'<div style="flex:1;background:#ffffff;border:1px solid #eef2f6;'
                f'border-radius:14px;padding:14px 16px 12px;">'
                f'<span style="display:inline-block;background:{_bg};color:{_fg};'
                f'border-radius:10px;padding:4px 12px;font-size:var(--fs-meta);'
                f'font-weight:600;white-space:nowrap;">{_lb}</span>'
                f'<div style="font-size:32px;font-weight:800;color:#0f172a;'
                f'line-height:1.15;margin-top:6px;">{_v}</div></div>'
                for _lb, _v, _fg, _bg in _KPI)
            + '</div>', unsafe_allow_html=True)

    # ---------- action handlers ----------
    # (มี guard กันกดรัว/กดซ้ำ — ถ้าสถานะเปลี่ยนไปแล้วจากคลิกก่อนหน้า ไม่ทำซ้ำ)
    def _rlog(c):
        """📊 upsert ตารางวิจัยถาวร research_case_log (waiting time + AI vs actual
        + override) — fail-safe: พังก็เงียบ ไม่กระทบบอร์ด · เคส _demo ถูกข้ามในตัว"""
        try:
            from research_log import log_case_state
            log_case_state(c)
        except Exception as _rx:
            print(f"[research_log] ข้าม: {_rx}")

    def _do_arrive(idx):
        if cases[idx].get('status') != 'not_arrived':
            return  # กดซ้ำ/สถานะเปลี่ยนแล้ว — ไม่ทำซ้ำ
        cases[idx]['status'] = 'holding_pre'
        cases[idx]['time_arrived_holding'] = _now()
        _rlog(cases[idx])               # 📊 จุดเริ่มนาฬิกา waiting time
        _mark_board_dirty(cases[idx])   # CR-2: เครื่องนี้แก้จริง → ค่อยเซฟ + กันถูกดึงทับ
        _toast_ok("รับเข้าแล้ว ✓")
        _rerun_board()

    def _do_enter(idx, R):
        if cases[idx].get('status') != 'holding_pre':
            return  # กันกดรัว
        # 🚫 กันเข้าห้องที่ถูก "ปิด" ในหน้าตั้งค่า — เคสที่ schedule ผูกห้องปิดมา ก็เข้าไม่ได้
        if R and R not in {_r for _r, _ in _enabled_room_options()}:
            _toast_err_sound()
            st.warning(f"ห้อง {_loc(cases[idx])} ถูกปิดอยู่ (ตั้งค่า) — "
                       f"เปิดใช้งานห้องในหน้า ⚙️ ตั้งค่า ก่อน หรือเลือกห้องอื่น")
            return
        # 🔁 29 พ.ย. 2026 (มุคกี้สั่ง : ลดการกด): ห้องยังมีเคสที่ลืมกดเสร็จ → ปิดเคสเดิมให้เอง
        #    แทนการบังคับให้ไปกดเสร็จที่เคสเดิมก่อน (เดิมปุ่มขึ้น "ห้องไม่ว่าง")
        _n_auto = auto_finish_room(cases, idx, R, _rid)
        now = _now()
        cases[idx]['status'] = 'in_or'
        cases[idx]['or_room_assigned'] = R
        cases[idx]['time_entered_or'] = now
        _rk = R if R else 1
        _rm = st.session_state.or_rooms.setdefault(_rk, {
            'status': 'ว่าง', 'current_case': None, 'start_time': None,
            'predicted_time': None, 'override_time': None, 'is_emergency': False,
            'staff': {'scrub': '', 'circulating': ''},
            'name': room_label(R) if R else 'OR', 'specialty': ''})
        _rm['status'] = 'กำลังผ่าตัด'
        _rm['current_case'] = cases[idx]
        _rm['start_time'] = now
        _rm['predicted_time'] = cases[idx].get('effective_min', 30)
        st.session_state.statistics['total_cases'] += 1
        _rlog(cases[idx])               # 📊 ปิดนาฬิกา waiting time (ได้ wait_holding_min)
        _mark_board_dirty(cases[idx])   # CR-2
        _toast_ok("เข้าห้องแล้ว ✓ (กดเสร็จเคสเดิมในห้องให้แล้ว)" if _n_auto else "เข้าห้องแล้ว ✓")
        _rerun_board()

    def _do_finish(idx, R, dest):
        # 🏁 logic กลางย้ายไป apply_finish (2 ส.ค. 2026) — จอโฟกัส demo ใช้ร่วม
        if apply_finish(cases, idx, R, dest):
            _toast_ok("ผ่าเสร็จ ✓")
        _rerun_board()

    def _do_undo(idx):
        """ย้อนสถานะกลับหนึ่งขั้น (กันกดพลาด) — คืนค่าตัวนับ/ห้อง/history ให้ถูก."""
        c = cases[idx]
        s = c['status']
        if s == 'holding_pre':
            c['status'] = 'not_arrived'
            c['time_arrived_holding'] = None
        elif s == 'in_or':
            c['status'] = 'holding_pre'
            c['time_entered_or'] = None
            c.pop('time_entered_or_pressed', None)   # 🕒 ย้อนเข้าห้อง = ล้างเวลากดจริงด้วย
            _rk = c.get('or_room_assigned') or 1
            st.session_state.or_rooms.setdefault(_rk, {}).update(
                {'status': 'ว่าง', 'current_case': None, 'start_time': None})
            st.session_state.statistics['total_cases'] = max(
                st.session_state.statistics['total_cases'] - 1, 0)
        elif s in ('holding_post', 'recovery'):
            # 🏁 logic กลางย้ายไป apply_undo_finish (2 ส.ค. 2026) — จอโฟกัสใช้ร่วม
            #    (rlog/dirty ที่ท้ายฟังก์ชันซ้ำกับใน apply = upsert เดิม ไม่มีผลข้างเคียง)
            apply_undo_finish(cases, idx)
        elif s == 'discharged':
            c['status'] = 'holding_post'
            c['time_discharged'] = None
        _rlog(c)               # 📊 undo แล้วเขียนสถานะล่าสุดทับ — ตารางวิจัยตรงกับบอร์ดเสมอ
        # CR-2 + 🚦 CR-3: undo=True → ได้รับอนุญาตให้ย้อนขั้นตอน merge (เจตนาคน)
        _mark_board_dirty(c, undo=True)
        _toast_ok("ย้อนสถานะแล้ว ↩️")
        _rerun_board()

    # ---------- กระดานติดตาม (production tracking board) ----------
    from tracking_board import render_tracking_board
    import tracking_board as _tbm
    # 🎓 โหมดสอนการใช้ : บอกแถวเป้าหมายผ่านตัวแปรประจำเธรด แล้วล้างทันทีหลังวาด
    #    (เธรดถูกใช้ซ้ำข้าม session ถ้าไม่ล้าง กรอบจะไปโผล่บนจอคนอื่น)
    _tbm._tl.tut_target, _tbm._tl.tut_hint = _tut_row, _tut_hint
    try:
        render_tracking_board(cases, _do_arrive, _do_enter, _do_finish, _do_undo,
                              _loc, _rid, _tlabel, _sched_min,
                              room_opts=_enabled_room_options(),
                              mark_dirty=_mark_board_dirty)
    finally:
        _tbm._tl.tut_target, _tbm._tl.tut_hint = None, ''

    # 💾 บันทึก snapshot บอร์ดปัจจุบัน — เฉพาะตอน "เครื่องนี้เพิ่งแก้จริง" (CR-2)
    #    เลิกเซฟทุก rerun แล้ว → กัน rerun เฉย ๆ (เปิด popover/refresh) เขียนทับเครื่องอื่น
    # 🖥️ แอป DEMO: เซฟขึ้นบอร์ดกลางแม้อยู่โหมดสาธิต (ทุกจอ demo เห็นปุ่มที่กด)
    if (cases and (_is_demo_instance or not st.session_state.get('_or_demo'))
            and st.session_state.get('_board_dirty')):
        if _save_board_snapshot(cases):
            st.session_state['_board_dirty'] = False   # เซฟสำเร็จ = สะอาด รอบหน้าดึงผลรวมได้
        # เซฟล้ม → คง dirty ไว้: (1) กัน pull ทับงานที่ยังไม่ขึ้น DB (บรรทัด 495)
        # (2) rerun หน้า/tick หน้า จะ retry เซฟเองอัตโนมัติ · เตือนผู้ใช้เมื่อล้มติดกัน >2 (M-09)


# ============================================================================
# (page_statistics ถูกถอดออก 4 ก.ค. 2026 — ไม่ถูก route จากเมนูตั้งแต่ยุค sidebar
#  สถิติจริงย้ายไปหน้า "📈 สถิติย้อนหลัง" ใน main_or_admin นานแล้ว
#  ต้องการคืน → ดู git history ก่อน commit "chore: ตัดโค้ดตาย")
# ============================================================================

# ════════════════════════════════════════════════════════════════════
# 🚪🎯 จอห้องผ่าตัดแบบโฟกัส — ทดลองในแอป DEMO (มุคกี้เคาะ 3 ส.ค. 2026)
#    ตาม skill or-patient-tracking-dashboard: "one decision only" —
#    จอห้องเห็นเคสตัวเอง + ปุ่มปลายทาง 2 ปุ่มใหญ่ (Hick's + Fitts's Law)
#    production ยังใช้บอร์ด 3 แท็บเดิม · route เลือกที่ main_or_app
# ════════════════════════════════════════════════════════════════════
def page_room_focus(room_no):
    _room_focus_fragment(room_no)


@_fragment(run_every=30)
def _room_focus_fragment(room_no):
    from room_config import room_label
    from main_or_db import mask_patient_name
    _flush_toast()   # 🎨 โชว์ toast ที่ฝากไว้จากปุ่มรอบก่อน (ทุก instance)
    _flush_sound()   # 🔊 เล่นเสียงที่ฝากไว้จากปุ่มรอบก่อน (demo+production)

    # 🟢 heartbeat แถบ "ใครออนไลน์" — จอประจำห้องเปิดค้างทั้งวัน ไม่มี full run
    #    คีย์นับเป็น "ต่อห้อง" (ดู presence.beat) กด 🔄 กี่ครั้งก็ยังนับ 1
    try:
        from presence import beat as _presence_beat
        _presence_beat()
    except Exception:
        pass

    # ดึงบอร์ดกลางทุกรอบ (จอนี้ไม่มีช่องพิมพ์ — ดึงได้เสมอ เว้นมีงานค้างยังไม่เซฟ)
    if not st.session_state.get('_board_dirty'):
        _shared = _load_board_snapshot()
        if _shared is not None:
            st.session_state.patient_cases = _shared
            st.session_state['_board_last_pull_wall'] = _now().strftime('%H:%M:%S')
    cases = st.session_state.patient_cases

    def _r(c):
        try:
            return int(float(c.get('room')))
        except (TypeError, ValueError):
            return None

    # Fitts's Law: เป้าใหญ่ กดถนัดแม้สวมถุงมือ
    # 🔤 9 ส.ค. 2026 (มุคกี้สั่ง): จอนี้ออกด่านเร็ว (?room=) ก่อนถึง main_or_app
    #    จะ inject_theme() ปกติ — การ์ด ✏️ แก้เวลา ใช้ widget เนทีฟ Streamlit
    #    (markdown/caption/number_input/form_submit_button) เลยหลุด floor 18px
    #    ของแอป ต้องกำหนดเองที่นี่ตรง ๆ
    # 💜 ปุ่ม ห้องพักฟื้น: สีม่วงอ่อนคู่เดียวกับชิปสถานะบนบอร์ดวันนี้
    #    (_STATUS_META['recovery'] ใน tracking_board.py = #6b21a8 บนพื้น #edd2ff)
    # ⚠️ font-size ที่ตัว <button> ไม่มีผลกับข้อความบนปุ่ม — Streamlit ห่อ label
    #    ไว้ใน <p>/<div> ข้างใน ซึ่งมี font-size ของตัวเองทับอยู่ ต้องระบุที่ลูก
    #    ด้วยเสมอ (เดิมตั้ง 22px ที่ button แล้วตัวหนังสือไม่ขยับ)
    st.markdown("""<style>
    div[data-testid="stButton"] > button {height:76px; font-weight:700;}
    div[data-testid="stButton"] > button p,
    div[data-testid="stButton"] > button div,
    div[data-testid="stButton"] > button span,
    div[data-testid="stFormSubmitButton"] button p,
    div[data-testid="stFormSubmitButton"] button div,
    div[data-testid="stFormSubmitButton"] button span {
        font-size:20px !important; font-weight:700 !important;
    }
    .st-key-rf_fin_rec button {
        background-color:#edd2ff !important; color:#6b21a8 !important;
        border-color:#edd2ff !important;
    }
    .st-key-rf_refresh button {height:46px !important;}
    div[data-testid="stNumberInput"] input {font-size:20px !important;}
    div[data-testid="stFormSubmitButton"] button {height:56px;}
    </style>""", unsafe_allow_html=True)

    # 🔄 ปุ่มรีเฟรช (มุคกี้สั่ง 9 ส.ค. 2026): จอนี้ซิงก์เองทุก 30 วินาที แต่บางที
    #    พยาบาลอยากเห็นผลที่จอรับ-ส่งเพิ่งกดทันที ไม่อยากรอ · ห้ามกด F5 เพราะ
    #    จะโหลดหน้าใหม่ทั้งหน้า (ช้ากว่ามาก และหลุดออกจากโหมดจอประจำห้องได้)
    #    ⚠️ ตั้งใจไม่ล้าง _board_dirty: ถ้าบันทึกขึ้นบอร์ดกลางไม่สำเร็จ (เน็ตหลุด)
    #       ค่าที่พยาบาลเพิ่งกดยังค้างอยู่ในเครื่อง การดึงทับจะทำให้หายไปเงียบ ๆ
    _hl, _hr = st.columns([4, 1], vertical_alignment="center")
    with _hl:
        st.markdown(f"### 🚪 {room_label(room_no)}")
    with _hr:
        if st.button("🔄 รีเฟรช", key="rf_refresh", width='stretch',
                     help="ดึงสถานะล่าสุดจากบอร์ดกลางทันที (ห้ามกด F5)"):
            _rerun_board()

    cur = next((i for i, c in enumerate(cases)
                if c.get('status') == 'in_or' and _r(c) == room_no), None)

    if cur is not None:
        c = cases[cur]
        eff = int(c.get('effective_min') or c.get('ai_predicted_min')
                  or c.get('predicted_min') or 30)
        ent = c.get('time_entered_or')
        elapsed = (max(int((_now() - ent).total_seconds() / 60), 0)
                   if (ent is not None and hasattr(ent, 'hour')) else 0)
        over = elapsed > eff
        pct = min(int(elapsed / max(eff, 1) * 100), 100)
        chip = (('<span style="background:#FBE9E8;color:#A32D2D;border-radius:999px;'
                 'padding:5px 18px;font-size:18px;font-weight:700;">เกินเวลา</span>')
                if over else
                ('<span style="background:#E1F5EE;color:#085041;border-radius:999px;'
                 'padding:5px 18px;font-size:18px;font-weight:700;">กำลังผ่า</span>'))
        bar_color = '#A32D2D' if over else '#1D9E75'
        st.markdown(
            f'<div style="background:#fff;border:2px solid #1D9E75;border-radius:16px;'
            f'padding:20px 24px;margin-bottom:14px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;">'
            f'<span style="font-size:26px;font-weight:800;color:#0f172a;">'
            f'{mask_patient_name(c.get("name") or "-")}</span>{chip}</div>'
            f'<div style="font-size:18px;color:#475569;margin-top:4px;">'
            f'{(c.get("procedure") or "-")}</div>'
            f'<div style="background:#eef2f6;height:12px;border-radius:6px;'
            f'margin:16px 0 8px;overflow:hidden;">'
            f'<div style="background:{bar_color};height:100%;width:{pct}%;'
            f'border-radius:6px;transition:width 1s ease;"></div></div>'
            f'<div style="display:flex;justify-content:space-between;font-size:18px;'
            f'color:#475569;"><span>ผ่าไป {elapsed} นาที</span>'
            f'<span>ทำนาย ~{eff} นาที</span></div>'
            f'</div>', unsafe_allow_html=True)
        # ✏️ แก้เวลาทำนายใช้ห้อง — ย้ายมาอยู่เหนือปุ่มผ่าเสร็จ (9 ส.ค. 2026
        #    มุคกี้สั่ง): แก้ระหว่างเคสยังดำเนินอยู่ ก่อนกดปิดจ็อบ — ไล่ตามลำดับ
        #    เหตุการณ์จริง ดูเคส → ปรับเวลาถ้าจำเป็น → กดเสร็จ → ดูคิวถัดไป
        #    ทั้ง demo และ production — บันทึกเวลาแล้วดันขึ้นบอร์ดกลางทันที
        _ce = cases[cur]
        _eff0 = int(_ce.get('effective_min') or _ce.get('ai_predicted_min')
                    or _ce.get('predicted_min') or 30)
        with st.container(border=True):
            _ecol1, _ecol2 = st.columns([3, 2])
            with _ecol1:
                st.markdown('<span style="font-size:18px;font-weight:600;'
                             'color:#0f172a;">✏️ แก้เวลาทำนายใช้ห้อง</span>',
                             unsafe_allow_html=True)
                st.markdown('<span style="font-size:18px;color:#64748b;">'
                             'แก้ได้เฉพาะเคสที่กำลังผ่าของห้องนี้</span>',
                             unsafe_allow_html=True)
            with _ecol2:
                with st.form("rf_ov_form", border=False):
                    _fcol1, _fcol2 = st.columns([3, 2])
                    with _fcol1:
                        # 🔑 key ต้องแยกตามเคส (เหมือนบอร์ดหลักที่ใช้ tb_ov_<idx>)
                        #    ถ้าใช้ key เดียวทุกเคส Streamlit จะจำค่าเดิมไว้ แล้ว
                        #    "ไม่สนใจ" ค่า value= ที่ส่งเข้าไป → เคสถัดไปที่เข้าห้อง
                        #    จะเห็นตัวเลขของเคสก่อนหน้าค้างอยู่ กดบันทึกพลาดได้
                        #    และค่าผิดจะไหลลง override_log ซึ่งเป็นข้อมูลวิจัย
                        _new_t = st.number_input("นาที", min_value=5, max_value=600,
                                                 value=_eff0,
                                                 key=f"rf_ov_{_ce.get('id') or cur}",
                                                 label_visibility="collapsed")
                    with _fcol2:
                        _sv = st.form_submit_button("💾 บันทึก", width='stretch')
        if _sv and int(_new_t) != _eff0:
            # ✏️ กันพิมพ์ผิดหลัก — เกณฑ์เดียวกับบอร์ดหลัก (ตรวจระบบข้อ 8)
            _ovk = f"_ov_confirm_rf_{_ce.get('id') or cur}"
            _ovwarn = ''
            try:
                from main_or_core import override_sanity_warning
                _ovwarn = override_sanity_warning(
                    int(_new_t), _ce.get('ai_predicted_min')
                    or _ce.get('predicted_min'))
            except Exception as _wx:
                print(f"[override] ตรวจค่าผิดปกติไม่สำเร็จ: {_wx}")
            if _ovwarn and st.session_state.get(_ovk) != int(_new_t):
                st.session_state[_ovk] = int(_new_t)
                st.warning(_ovwarn)
            else:
                st.session_state.pop(_ovk, None)
                # 🔗 ทางเดินเดียวกับ ✏️ บนบอร์ดหลัก: override + log + ขึ้นบอร์ดกลาง
                _ce['user_override_min'] = int(_new_t)
                _ce['effective_min'] = int(_new_t)
                try:
                    from main_or_db import log_override
                    log_override(_ce, int(_new_t))
                except Exception as _ex:
                    print(f"[override_log] log_override ล้มเหลว: {_ex}")
                _mark_board_dirty(_ce)   # 👣 + ⏳ ประทับเวลาใช้งาน/ทำเครื่องหมายแก้จริง
                _save_board_snapshot(cases)
                st.session_state['_board_dirty'] = False
                _toast_ok("บันทึกเวลาแล้ว ✓")
                _rerun_board()

        # 🔤 9 ส.ค. 2026: font-size:18px ตรง ๆ (จอนี้ไม่ผ่าน inject_theme())
        #    + แก้ em dash → ":" ตามกติกา UI (นร 0106 ไม่เกี่ยว แต่กติกาแอปเอง)
        st.markdown('<span style="font-size:18px;font-weight:600;color:#0f172a;">'
                     'ผ่าเสร็จ : ส่งผู้ป่วยไปที่</span>', unsafe_allow_html=True)
        b1, b2 = st.columns(2)
        if b1.button("🚪 ห้องรับ-ส่ง", key="rf_fin_hold", width='stretch',
                     type='primary'):
            if apply_finish(cases, cur, room_no, 'ห้องรับ-ส่ง'):
                _save_board_snapshot(cases)
                st.session_state['_board_dirty'] = False
                _toast_ok("ผ่าเสร็จ ✓ → ห้องรับ-ส่ง")
            _rerun_board()
        if b2.button("🛏️ ห้องพักฟื้น", key="rf_fin_rec", width='stretch'):
            if apply_finish(cases, cur, room_no, 'ห้องพักฟื้น'):
                _save_board_snapshot(cases)
                st.session_state['_board_dirty'] = False
                _toast_ok("ผ่าเสร็จ ✓ → ห้องพักฟื้น")
            _rerun_board()
    else:
        nxt = [c for c in cases if _r(c) == room_no
               and c.get('status') in ('not_arrived', 'holding_pre')]
        if nxt:
            n0 = sorted(nxt, key=lambda c: (
                0 if c.get('status') == 'holding_pre' else 1,
                c.get('ororder') or 999))[0]
            _st_txt = ('พร้อมแล้วที่ห้องรับ-ส่ง' if n0.get('status') == 'holding_pre'
                       else 'ยังไม่มา')
            st.info(f"ห้องว่าง : คิวถัดไป: **{mask_patient_name(n0.get('name') or '-')}** · "
                    f"{n0.get('procedure', '-')} ({_st_txt})\n\n"
                    f"จอรับ-ส่งเป็นผู้กด 'เข้าห้อง' · คิวของห้องนี้เหลือ {len(nxt)} เคส")
        else:
            st.success("ห้องว่าง : ไม่มีเคสค้างของห้องนี้แล้ววันนี้ 🎉")

    # ═══════ 🔔 กระดิ่งเรียกคิวถัดไป (rev.4 UX มุคกี้แก้ 14 ส.ค. 2026) ═══════
    #    rev.3 เคยเป็นกล่องใหญ่แยกเหนือรายการคิว — มุคกี้บอกงง: กระดิ่งต้องเกาะ
    #    อยู่บนแถวเคสถัดไปในรายการ "คิวรอของห้อง" เลย กดกระดิ่งก่อน แล้วค่อย
    #    pop up คำถามยืนยัน (ใช้ st.popover — กดกระดิ่งแล้วกล่องยืนยันเด้งใต้ปุ่ม
    #    แตะที่อื่นคือปิด/ไม่เรียก) · กระดิ่ง = "ใกล้เสร็จแล้ว เรียกเคสถัดไปมารอ
    #    ได้เลย ไม่ต้องรอถึงเวลา" → สัญญาณ + เวลาที่กดขึ้นที่จอรับ-ส่ง
    #    (แถบเขียวใต้การ์ดเคส + เสียงติ๊ง) · ยกเลิกได้จากจอนี้ (ใน popover ↩️)
    try:
        from call_queue import (next_call_map as _cq_map, apply_call as _cq_call,
                                apply_undo_call as _cq_undo, fmt_hhmm as _cq_fmt,
                                CALL_EARLY_WARN_MIN as _CQ_EARLY)
        from tracking_board import _turnover_map as _cq_tov
        _cmap = _cq_map(cases, _now(), _cq_tov())
    except Exception as _cqx:
        print(f"[call_queue] จอห้อง: คำนวณคิวเรียกไม่สำเร็จ: {_cqx}")
        _cmap = {}
    _nc = _cmap.get(room_no)
    _ncase, _cdt = _nc if _nc else (None, None)

    def _push_call_change(msg):
        """ทางเดินเดียวกับปุ่มอื่นของจอห้อง: log วิจัย → dirty → เซฟขึ้น
        บอร์ดกลางทันที → toast → rerun (จอรับ-ส่งเห็นในรอบซิงก์ถัดไป)"""
        try:
            from research_log import log_case_state
            log_case_state(_ncase)
        except Exception as _rx:
            print(f"[research_log] ข้าม: {_rx}")
        _mark_board_dirty(_ncase)
        _save_board_snapshot(cases)
        st.session_state['_board_dirty'] = False
        _toast_ok(msg)
        _rerun_board()

    def _render_call_bell():
        """🔔 ปุ่มกระดิ่งท้ายแถวเคสถัดไป — กดแล้ว popover ยืนยันเด้งขึ้น"""
        _ct = _ncase.get('call_time')
        if _ct is not None and hasattr(_ct, 'hour'):
            # แจ้งไปแล้ว — ปุ่มกลายเป็น ↩️ ไว้ยกเลิกกรณีกดผิด
            with st.popover("↩️", help="แจ้งเรียกไปแล้ว : กดเพื่อยกเลิก (กดผิด)"):
                st.caption(f"🔔 แจ้งเรียกไปเมื่อ {_ct.strftime('%H:%M')} น. : "
                           "จอรับ-ส่งกำลังตามผู้ป่วยมารอ "
                           "สัญญาณจะหายเองเมื่อกดรับเข้า")
                if st.button("↩️ ยกเลิกการแจ้ง (กดผิด)", key="rf_call_undo",
                             width='stretch'):
                    if _cq_undo(_ncase):
                        try:
                            from main_or_db import log_call_event
                            log_call_event(_ncase, 'undo')
                        except Exception as _ex:
                            print(f"[call_log] log undo ล้มเหลว: {_ex}")
                        _push_call_change("ยกเลิกการแจ้งแล้ว ↩️")
                    _rerun_board()
            return
        with st.popover("🔔", help="ใกล้ผ่าเสร็จแล้ว : เรียกเคสถัดไปมารอได้เลย"):
            _diff = int((_cdt - _now()).total_seconds() // 60)
            st.markdown(f'<span style="font-size:18px;font-weight:700;'
                        f'color:#0f172a;">🔔 เรียกเคสนี้มารอเลยใช่ไหม</span><br>'
                        f'<span style="font-size:18px;color:#475569;">'
                        f'{mask_patient_name(_ncase.get("name") or "-")} · '
                        f'{(_ncase.get("procedure") or "-")}</span>',
                        unsafe_allow_html=True)
            st.caption(f"AI แนะนำตามมารอ ~{_cdt.strftime('%H:%M')} น. · "
                       f"ตอนนี้ {_now().strftime('%H:%M')} น.")
            if _diff > _CQ_EARLY:
                st.caption(f"⚠️ เร็วกว่าเวลาแนะนำ {_diff} นาที : "
                           "ผู้ป่วยอาจขึ้นมารอนานเกิน 1 ชั่วโมง")
            if st.button("🔔 ใช่ เรียกเลย", key="rf_call_yes",
                         type='primary', width='stretch'):
                if _cq_call(_ncase, _now(), f'room:{room_no}',
                            planned_hhmm=_cq_fmt(_cdt)):
                    try:
                        from main_or_db import log_call_event
                        log_call_event(_ncase, 'call', ai_hhmm=_cq_fmt(_cdt),
                                       new_hhmm=_cq_fmt(_ncase.get('call_time')))
                    except Exception as _ex:
                        print(f"[call_log] log call ล้มเหลว: {_ex}")
                    _push_call_change("แจ้งเรียกคิวถัดไปแล้ว 🔔")
                _rerun_board()
            st.caption("ยังไม่เรียก : แตะที่อื่นเพื่อปิด")

    # 🕓 คิวรอของห้อง — เต็มความกว้าง อยู่ล่างสุด (9 ส.ค. 2026 มุคกี้สั่ง: ย้าย
    #    ออกจากคอลัมน์ขวาเดิมที่วางคู่กับแก้เวลา ทำให้หน้าจอเอียง สูงไม่เท่ากัน)
    st.markdown("---")
    _wait = [c for c in cases if _r(c) == room_no
             and c.get('status') in ('not_arrived', 'holding_pre')]
    st.markdown(f'<span style="font-size:18px;font-weight:600;color:#0f172a;">'
                f'🕓 คิวรอของ {room_label(room_no)} ({len(_wait)} เคส)</span>',
                unsafe_allow_html=True)
    try:
        from tracking_board import queue_change_label as _qcl
        _qcl_txt = _qcl(_wait)
        if _qcl_txt:
            st.markdown('<div style="font-size:16px;color:#0c447c;font-weight:600;'
                        f'margin:2px 0 1rem;">{_qcl_txt}</div>', unsafe_allow_html=True)
    except Exception as _qlx:
        print(f"[queue] จอห้อง: แสดงเวลาปรับคิวไม่สำเร็จ: {_qlx}")
    if _wait:
        # 🔒 กติกาเดียวกับบอร์ดหลัก: โชว์ล็อกคิวเมื่อเลขคิวในห้อง "ไม่ซ้ำกัน"
        _ords = []
        for _x in cases:
            if _r(_x) != room_no or _x.get('is_tf'):
                continue
            try:
                _xo = int(_x.get('ororder'))
            except (TypeError, ValueError):
                continue
            if _xo and _xo != 99:
                _ords.append(_xo)
        _lock_ok = len(_ords) == len(set(_ords))

        def _skey(c):
            try:
                _sm = (int(c.get('sched_hour') or 8) * 60
                       + int(c.get('sched_min') or 0))
            except (TypeError, ValueError):
                _sm = 9999
            if c.get('q_manual'):
                # 🔀 15 พ.ย. 2026: คิวที่คนจัดเอง เรียงตามเลขคิวล้วน
                return (-1, 0, c.get('ororder') or 999)
            return (0 if c.get('status') == 'holding_pre' else 1,
                    _sm, c.get('ororder') or 999)

        # 🔔 rev.4: แถวของ "เคสถัดไปที่กระดิ่งเรียกได้" แยก render ด้วย st.columns
        #    เพื่อวางปุ่มกระดิ่งท้ายแถว (HTML ล้วนใส่ปุ่ม Streamlit ไม่ได้) —
        #    แถวอื่นยังเป็น HTML ต่อเนื่องตามเดิม สะสมไว้แล้ว flush เป็นช่วง ๆ
        _pending_rows = []

        def _flush_rows():
            if _pending_rows:
                st.markdown(''.join(_pending_rows), unsafe_allow_html=True)
                _pending_rows.clear()

        _wait_sorted = sorted(_wait, key=_skey)
        for _w in _wait_sorted:
            _t = ('TF' if _w.get('is_tf') else
                  f"{int(_w.get('sched_hour') or 8):02d}:"
                  f"{int(_w.get('sched_min') or 0):02d}")
            try:
                _o = int(_w.get('ororder'))
            except (TypeError, ValueError):
                _o = None
            # 🔀 15 พ.ย. 2026 (มุกกี้สั่ง): เลขคิวตัวใหญ่ซ้ายสุดของแถว ปุ่มคิวถัดไปอยู่ติดกัน
            _man = bool(_w.get('q_manual') and _o and _o != 99)
            _has_q = _man or bool(_lock_ok and _o and _o != 99 and not _w.get('is_tf'))
            if _has_q:
                _qbox = ('background:#e6f1fb;color:#0c447c;' if _man
                         else 'background:#f1f5f9;color:#0f172a;')
                _qlock = '' if _man else '<span style="font-size:14px;margin-right:4px;">🔒</span>'
                _qbig = (f'<div style="{_qbox}border-radius:10px;padding:6px 0;margin:3px 0;text-align:center;'
                         f'font-size:24px;font-weight:700;white-space:nowrap;">{_qlock}คิว {_o}</div>')
            else:
                _qbig = ''
            _ai = int(_w.get('effective_min') or _w.get('predicted_min') or 0)
            _ai_txt = f' · AI ~{_ai} นาที' if _ai else ''
            _is_bell_row = (_ncase is not None and _w is _ncase)
            if _w.get('status') == 'holding_pre':
                _chip = ('<span style="background:#fdf3dd;color:#9a6700;'
                         'border-radius:10px;padding:4px 14px;font-size:18px;'
                         'white-space:nowrap;">รอผ่าตัด</span>')
            else:
                _chip = ('<span style="background:#f1f5f9;color:#64748b;'
                         'border-radius:10px;padding:4px 14px;font-size:18px;'
                         'white-space:nowrap;">ยังไม่มา</span>')
            # สถานะการเรียกของเคสถัดไป — โชว์ในแถวเลย (คู่กับปุ่มกระดิ่งท้ายแถว)
            _call_txt = ''
            if _is_bell_row:
                _bct = _ncase.get('call_time')
                if _bct is not None and hasattr(_bct, 'hour'):
                    _call_txt = (f'<span style="color:#1b7f4b;font-weight:700;'
                                 f'white-space:nowrap;">🔔 แจ้งเรียกแล้ว '
                                 f'{_bct.strftime("%H:%M")}</span>')
                elif _cdt is not None:
                    _cdiff = int((_cdt - _now()).total_seconds() // 60)
                    _call_txt = (
                        f'<span style="color:#9a6700;font-weight:700;'
                        f'white-space:nowrap;">ควรตามมารอตั้งแต่ '
                        f'{_cdt.strftime("%H:%M")}</span>' if _cdiff < 0 else
                        f'<span style="color:#2f7d52;font-weight:600;'
                        f'white-space:nowrap;">ตามมารอ ~{_cdt.strftime("%H:%M")}'
                        f'</span>')
            _row = (
                f'<div style="display:flex;align-items:center;gap:10px;'
                f'border-top:1px solid #eef2f6;padding:9px 0;font-size:18px;">'
                f'<span style="color:#94a3b8;white-space:nowrap;">{_t}</span>'
                f'<span style="font-weight:600;color:#0f172a;white-space:nowrap;">'
                f'{mask_patient_name(_w.get("name") or "-")}</span>'
                f'<span style="color:#64748b;flex:1;min-width:0;overflow:hidden;'
                f'text-overflow:ellipsis;white-space:nowrap;">'
                f'{(_w.get("procedure") or "-")}{_ai_txt}</span>'
                f'{_call_txt}{_chip}</div>')
            # 🔀 15 พ.ย. 2026 (มุกกี้สั่ง): ปุ่ม "ทำเป็นคิวถัดไป" ท้ายแถวที่ยังไม่ใช่หัวคิว
            _can_move = (len(_wait_sorted) >= 2 and _w is not _wait_sorted[0])

            def _move_btn(_case=_w):
                if st.button("⬆️ คิวถัดไป",
                             key=f"rf_qn_{_case.get('id') or id(_case)}",
                             width='stretch',
                             help="เคสนี้ขึ้นเป็นคิวถัดไปของห้อง ที่เหลือเลื่อนลงตามลำดับเดิม"):
                    from tracking_board import queue_make_next
                    if queue_make_next(cases, _case, f'room:{room_no}', _mark_board_dirty,
                                       force=True):
                        _save_board_snapshot(cases)
                        st.session_state['_board_dirty'] = False
                        _toast_ok("เปลี่ยนคิวถัดไปแล้ว 🔀")
                    _rerun_board()

            # แถวเดียวกันทุกเคส : [เลขคิวตัวใหญ่] [ปุ่มคิวถัดไป หรือป้ายคิวถัดไป] [รายละเอียด] [กระดิ่ง]
            _is_head = (_w is _wait_sorted[0])
            _rq, _rb, _rc1, _rc2 = st.columns([1, 1.5, 7.5, 1], vertical_alignment="center")
            with _rq:
                st.markdown(_qbig, unsafe_allow_html=True)
            with _rb:
                if _can_move:
                    _move_btn()
                elif _is_head and _man:
                    _hh = _w.get('q_changed_hhmm') or ''
                    st.markdown(
                        '<div style="background:#e6f1fb;color:#0c447c;border-radius:10px;'
                        'padding:8px 6px;text-align:center;font-size:16px;font-weight:600;'
                        f'white-space:nowrap;">คิวถัดไป{(" · ปรับ " + _hh) if _hh else ""}</div>',
                        unsafe_allow_html=True)
            with _rc1:
                st.markdown(_row, unsafe_allow_html=True)
            with _rc2:
                if _is_bell_row:
                    _render_call_bell()
        _flush_rows()
        # 🔀 15 พ.ย. 2026: ↩️ เลิกทำ เฉพาะเครื่องที่กดเปลี่ยนคิว (ป้าย "คิวถัดไป · ปรับ" บนแถวบอกทุกจออยู่แล้ว
        #    เลิกใช้กล่องฟ้าใต้รายการ : เคยทับข้อความท้ายจอ)
        try:
            import time as _tqn
            from call_queue import queue_notices as _q_notices
            from call_queue import can_undo_make_next as _q_can_undo
            from tracking_board import queue_undo
            _qu = st.session_state.get('_q_undo') or {}
            for _n in _q_notices(cases, _tqn.time()):
                if _n['room'] != room_no:
                    continue
                if (_qu.get('room') == room_no and _qu.get('ts') == _n.get('ts')
                        and _q_can_undo(cases, _qu.get('prev'))):
                    _qa, _qb = st.columns([7, 2], vertical_alignment="center")
                    with _qb:
                        if st.button("↩️ ย้อนกลับการเปลี่ยนคิว", key=f"rf_qundo_{room_no}",
                                     width='stretch',
                                     help="คืนลำดับคิวก่อนการเปลี่ยนครั้งนี้"):
                            if queue_undo(cases, _mark_board_dirty):
                                _save_board_snapshot(cases)
                                st.session_state['_board_dirty'] = False
                                _toast_ok("คืนลำดับคิวเดิมแล้ว ↩️")
                            _rerun_board()
        except Exception as _qnx:
            print(f"[queue] จอห้อง: แสดงปุ่มเลิกทำเปลี่ยนคิวไม่สำเร็จ: {_qnx}")
        st.markdown('<span style="font-size:18px;color:#94a3b8;">'
                     'การรับเข้า/เข้าห้อง กดที่จอรับ-ส่ง · กระดิ่ง 🔔 ท้ายแถว'
                     'เคสถัดไป = เรียกมารอได้เลย ไม่ต้องรอถึงเวลา</span>',
                     unsafe_allow_html=True)
    else:
        st.markdown('<span style="font-size:18px;color:#64748b;">'
                     'ไม่มีเคสรอของห้องนี้แล้ววันนี้</span>', unsafe_allow_html=True)

    # ↩️ Forgiveness: เลิกทำการกดเสร็จล่าสุดของห้องนี้ (แก้กดพลาด/เลือกปลายทางผิด)
    done_last = next((i for i in range(len(cases) - 1, -1, -1)
                      if _r(cases[i]) == room_no
                      and cases[i].get('status') in ('holding_post', 'recovery')),
                     None)
    # 🩹 15 พ.ย. 2026 (มุกกี้สั่ง): (1) ห้องมีเคสใหม่กำลังผ่าแล้ว = ไม่ให้ย้อนเคสก่อนหน้า
    #    (เดิมย้อนได้ → ห้องเดียวมีเคสกำลังผ่า 2 ราย) (2) ต้องกดยืนยันอีกครั้ง กันแตะพลาด
    #    ปุ่มนี้ค้างบนจอทั้งวันและกดด้วยถุงมือ · คำยืนยันผูกกับรหัสเคส ไม่ค้างข้ามเคส
    _room_busy_now = any(_r(_x) == room_no and _x.get('status') == 'in_or'
                         for _x in cases)
    if done_last is not None and not _room_busy_now:
        _cu = cases[done_last]
        _uk = str(_cu.get('id') or done_last)
        if st.session_state.get('_rf_undo_ask') != _uk:
            if st.button(f"↩️ ย้อนกลับ : ดึง {mask_patient_name(_cu.get('name') or '-')} "
                         f"กลับเป็นกำลังผ่า", key="rf_undo"):
                st.session_state['_rf_undo_ask'] = _uk
                _rerun_board()
        else:
            st.warning(f"ยืนยันดึง {mask_patient_name(_cu.get('name') or '-')} "
                       f"กลับเป็นกำลังผ่า")
            _u1, _u2 = st.columns(2)
            if _u1.button("ยืนยัน ย้อนกลับ", key="rf_undo_ok", type="primary",
                          width='stretch'):
                st.session_state.pop('_rf_undo_ask', None)
                if apply_undo_finish(cases, done_last):
                    _save_board_snapshot(cases)
                    st.session_state['_board_dirty'] = False
                    _toast_ok("ย้อนสถานะแล้ว ↩️")
                _rerun_board()
            if _u2.button("ยกเลิก", key="rf_undo_no", width='stretch'):
                st.session_state.pop('_rf_undo_ask', None)
                _rerun_board()
    else:
        st.session_state.pop('_rf_undo_ask', None)

    if st.session_state.get('_board_last_pull_wall'):
        st.caption(f"อัปเดตล่าสุด {st.session_state['_board_last_pull_wall']} · "
                   "ซิงก์อัตโนมัติทุก 30 วินาที")
