# -*- coding: utf-8 -*-
"""
tests/test_board_state.py — ชุดทดสอบหัวใจของบอร์ด (11 ส.ค. 2026 · ตรวจระบบข้อ 10)
════════════════════════════════════════════════════════════════════════════
ทำไมต้องมี: apply_finish / apply_undo_finish / logic merge คือส่วนที่ "พังแล้ว
กระทบผู้ป่วยจริง" (บอร์ดบอกห้องว่างทั้งที่ยังผ่าอยู่ / สถานะถูกดึงย้อน) แต่เดิม
ตรวจด้วยการ mock ทีละครั้งด้วยมือทุกรอบที่แก้โค้ด ซึ่งลืมได้และไม่ครบ

วิธีรัน (ไม่ต้องติดตั้งอะไรเพิ่ม — โปรเจกต์นี้ไม่มี pytest):
    python tests\test_board_state.py
ถ้าเครื่องไหนมี pytest อยู่แล้วก็รันได้เหมือนกัน (ฟังก์ชันชื่อ test_* + assert ล้วน):
    pytest tests\test_board_state.py -q
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import st_stub                                     # noqa: E402

st = st_stub.install()                             # ต้องมาก่อน import โมดูลแอป

import main_or_core as C                           # noqa: E402
import main_or_pages as P                          # noqa: E402
import main_or_app as A                            # noqa: E402
import main_or_db as D                             # noqa: E402


# ═══════════════════════════════════════════════════════════════════════════
# 🔌 ตัดขาดจาก I/O จริงก่อนรันเทสต์ใด ๆ  ⛔ ห้ามลบบล็อกนี้
# ───────────────────────────────────────────────────────────────────────────
# บทเรียน 11 ส.ค. 2026: เทสต์รอบแรกเรียก _save_board_snapshot ตรง ๆ
# แล้วมันเขียนทั้ง data/_board_snapshot.json ของจริง "และ" board_state
# บน Supabase production (เพราะ .streamlit/secrets.toml ในเครื่องนี้ชี้ orsurg)
# = เคสปลอมชื่อ "TEST OPERATION" ไปโผล่บนบอร์ดกลางของจริง
#
# กติกาถาวรของไฟล์เทสต์นี้: ไม่แตะ DB จริง ไม่แตะไฟล์จริง ไม่ว่าเครื่องไหนรัน
# ═══════════════════════════════════════════════════════════════════════════
_FAKE_DB: dict = {}          # board_state ปลอมในหน่วยความจำ


def _isolate_io():
    import tempfile
    # ① snapshot ไปลงไฟล์ชั่วคราว ไม่ใช่ data/_board_snapshot.json ของจริง
    P._SNAPSHOT_PATH = os.path.join(
        tempfile.mkdtemp(prefix='orflow_test_'), '_board_snapshot.json')

    # ② ตัดทางเขียน/อ่าน DB ทุกเส้นที่ _save_board_snapshot ใช้
    #    (มัน import ข้างในฟังก์ชัน → patch ที่ตัวโมดูล main_or_db ได้ผลจริง)
    def _fake_save(op_date, payload):
        _FAKE_DB[str(op_date)] = payload
        return True

    def _fake_load(op_date):
        return _FAKE_DB.get(str(op_date))

    D.save_board_state = _fake_save
    D.load_board_state = _fake_load

    # ③ กันพลาดชั้นสุดท้าย: ถ้ามีอะไรเผลอเปิด connection จริง ให้ระเบิดทันที
    #    ดังกว่าเงียบ — เทสต์ที่แอบเขียน production คือสิ่งที่เรากำลังกันอยู่
    def _no_conn(*_a, **_k):
        raise AssertionError(
            "⛔ เทสต์พยายามเปิด connection ฐานข้อมูลจริง — ห้ามเด็ดขาด "
            "(ให้ mock ฟังก์ชันที่แตะ DB ในเทสต์นั้นแทน)")

    D.get_conn = _no_conn
    # ④ 23 พ.ย. 2026: ปิดทางเปิด connection ของ db_connection ด้วย (โหมด supabase ไม่สนพาธไฟล์
    #    เคยมีเทสต์ส่งพาธชั่วคราวแล้วเขียนลง Supabase จริง) · เทสต์ที่ต้องใช้ฐานให้ sqlite3.connect ไฟล์ชั่วคราว
    import db_connection as _dbc
    _dbc.get_connection = _no_conn


_isolate_io()


# ═════════════════════════════ helpers ═════════════════════════════

def _fresh_state():
    """ล้าง session_state + ตั้งค่าเริ่มต้นที่ apply_finish/undo ต้องใช้"""
    st.session_state.clear()
    for _k in st.calls:
        if isinstance(st.calls[_k], list):
            st.calls[_k].clear()
        else:
            st.calls[_k] = 0
    st.session_state['or_rooms'] = {}
    st.session_state['statistics'] = {
        'total_cases': 0, 'completed_cases': 0, 'cancelled_cases': 0,
        'case_history': [], 'predictions_history': []}


def _case(**kw):
    """เคสตัวอย่าง — ค่าตั้งต้นเป็นเคสสาธิต (_demo) เพื่อไม่ให้แตะ log วิจัยจริง"""
    c = {
        'id': 'C1', 'name': 'ทดสอบ ระบบ', 'hn': '9999999',
        'procedure': 'TEST OPERATION', 'surgeon': 'หมอทดสอบ',
        'room': 91, 'or_room_assigned': 91, 'division': '75',
        'status': 'in_or', 'case_type': 'Elective', 'is_emergency': False,
        'sched_hour': 9, 'sched_min': 0, 'is_tf': False,
        'ai_predicted_min': 60, 'predicted_min': 60, 'effective_min': 60,
        'user_override_min': None, 'actual_duration_min': None,
        'time_arrived_holding': None, 'time_entered_or': None,
        'time_exited_or': None, 'time_discharged': None,
        '_demo': True,
    }
    c.update(kw)
    return c


# ═══════════════ 1. state machine: ผ่าเสร็จ / ย้อนกลับ ═══════════════

def test_finish_sets_status_and_duration():
    """กด 'ผ่าเสร็จ' → สถานะเปลี่ยน + คิดเวลาที่ใช้จริงจากเวลาเข้าห้อง"""
    _fresh_state()
    c = _case(time_entered_or=P._now() - timedelta(minutes=75))
    cases = [c]
    assert P.apply_finish(cases, 0, 91, 'ห้องรับ-ส่ง') is True
    assert c['status'] == 'holding_post'
    assert c['time_exited_or'] is not None
    assert 70 <= c['actual_duration_min'] <= 80, c['actual_duration_min']
    assert st.session_state['statistics']['completed_cases'] == 1


def test_finish_to_recovery_sets_recovery_status():
    _fresh_state()
    c = _case(time_entered_or=P._now() - timedelta(minutes=30))
    assert P.apply_finish([c], 0, 91, 'ห้องพักฟื้น') is True
    assert c['status'] == 'recovery'


def test_finish_twice_is_ignored():
    """กดรัว/สองเครื่องกดพร้อมกัน — ครั้งที่สองต้องไม่นับซ้ำ"""
    _fresh_state()
    c = _case(time_entered_or=P._now() - timedelta(minutes=30))
    cases = [c]
    assert P.apply_finish(cases, 0, 91, 'ห้องรับ-ส่ง') is True
    assert P.apply_finish(cases, 0, 91, 'ห้องรับ-ส่ง') is False
    assert st.session_state['statistics']['completed_cases'] == 1


def test_finish_clamps_negative_duration():
    """นาฬิกาเครื่องเพี้ยน (เวลาเข้าห้องอยู่ในอนาคต) ต้องไม่ได้เวลาติดลบ"""
    _fresh_state()
    c = _case(time_entered_or=P._now() + timedelta(minutes=20))
    P.apply_finish([c], 0, 91, 'ห้องรับ-ส่ง')
    assert c['actual_duration_min'] >= 1


def test_undo_finish_restores_in_or():
    """กด ↩️ หลังกดเสร็จ → กลับเป็นกำลังผ่า + ตัวนับลดกลับ + ล้างเวลาออกห้อง"""
    _fresh_state()
    c = _case(time_entered_or=P._now() - timedelta(minutes=40))
    cases = [c]
    P.apply_finish(cases, 0, 91, 'ห้องรับ-ส่ง')
    assert P.apply_undo_finish(cases, 0) is True
    assert c['status'] == 'in_or'
    assert c['time_exited_or'] is None
    assert c['actual_duration_min'] is None
    assert st.session_state['statistics']['completed_cases'] == 0


def test_undo_finish_rejects_wrong_status():
    """↩️ ใช้ได้เฉพาะเคสที่เพิ่งกดเสร็จ — เคสกำลังผ่าอยู่ห้ามย้อน"""
    _fresh_state()
    assert P.apply_undo_finish([_case(status='in_or')], 0) is False
    assert P.apply_undo_finish([_case(status='not_arrived')], 0) is False


def test_undo_marks_intentional_undo():
    """↩️ ต้องติดธง undo ไว้ ไม่งั้น merge จะกันการย้อนของจริงทิ้ง"""
    _fresh_state()
    c = _case(time_entered_or=P._now() - timedelta(minutes=40))
    cases = [c]
    P.apply_finish(cases, 0, 91, 'ห้องรับ-ส่ง')
    P.apply_undo_finish(cases, 0)
    assert 'C1' in st.session_state.get('_board_undo_ids', set())


# ═══════════ 2. merge หลายเครื่อง: ห้ามสถานะถอยหลัง (CR-3) ═══════════

def test_phase_rank_order():
    assert (P._phase_rank({'status': 'not_arrived'})
            < P._phase_rank({'status': 'holding_pre'})
            < P._phase_rank({'status': 'in_or'})
            < P._phase_rank({'status': 'holding_post'})
            < P._phase_rank({'status': 'discharged'})
            < P._phase_rank({'status': 'removed'}))
    assert (P._phase_rank({'status': 'recovery'})
            == P._phase_rank({'status': 'holding_post'}))
    assert P._phase_rank({'status': 'อะไรไม่รู้'}) == 0
    assert P._phase_rank(None) == 0


def test_merge_blocks_status_regression():
    """แกนกลางของ CR-3: เครื่องค้างหน้าเก่ากด ✏️ ต้องไม่ดึงเคสกลับเป็นกำลังผ่า"""
    _fresh_state()
    mine = _case(status='in_or', effective_min=95, time_exited_or=None)
    theirs = _case(status='holding_post', effective_min=60,
                   time_exited_or='2026-08-11T10:30:00',
                   actual_duration_min=72)
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked is True
    assert out['status'] == 'holding_post'          # ขั้นของเคสคงของล่าสุด
    assert out['actual_duration_min'] == 72
    assert out['time_exited_or'] == '2026-08-11T10:30:00'
    assert out['effective_min'] == 95               # แต่สิ่งที่คนแก้ยังอยู่ครบ


def test_merge_keeps_ours_when_we_are_ahead():
    """เครื่องเราเดินหน้ากว่า → ของเราชนะทั้งก้อน (พฤติกรรมเดิม)"""
    _fresh_state()
    mine = _case(status='holding_post', actual_duration_min=50)
    theirs = _case(status='in_or', actual_duration_min=None)
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked is False
    assert out['status'] == 'holding_post'
    assert out['actual_duration_min'] == 50


def test_merge_same_phase_ours_wins():
    _fresh_state()
    mine = _case(status='in_or', effective_min=120)
    theirs = _case(status='in_or', effective_min=60)
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked is False and out['effective_min'] == 120


def test_merge_allows_intentional_undo():
    """↩️ ที่คนตั้งใจกด ต้องย้อนได้จริง ไม่ถูก guard บล็อก"""
    _fresh_state()
    mine = _case(status='in_or', time_exited_or=None)
    theirs = _case(status='holding_post', time_exited_or='2026-08-11T10:30:00')
    out, blocked = P._merge_case_no_regress(mine, theirs, allow_undo=True)
    assert blocked is False
    assert out['status'] == 'in_or'
    assert out['time_exited_or'] is None


def test_merge_no_counterpart_keeps_ours():
    """เคสที่อีกเครื่องยังไม่มี (เพิ่งเพิ่มเข้ามา) ต้องไม่หาย"""
    _fresh_state()
    mine = _case(status='holding_pre')
    for _theirs in (None, {}):
        out, blocked = P._merge_case_no_regress(mine, _theirs)
        assert blocked is False and out['status'] == 'holding_pre'


def test_merge_does_not_resurrect_removed_case():
    """เคสที่ถูกเอาออกจากบอร์ดแล้ว ห้ามเครื่องเก่าปลุกกลับมา"""
    _fresh_state()
    mine = _case(status='in_or')
    theirs = _case(status='removed')
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked is True and out['status'] == 'removed'


def test_merge_drops_stale_phase_field_not_in_theirs():
    """ถ้าของล่าสุดไม่มีช่องเวลานั้นแล้ว (ถูกล้างไป) ของเก่าต้องไม่ค้าง"""
    _fresh_state()
    mine = _case(status='in_or', time_entered_or='2026-08-11T09:00:00')
    theirs = {'id': 'C1', 'status': 'discharged'}
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked is True
    assert out['status'] == 'discharged'
    assert 'time_entered_or' not in out


# ═════════ 3. ✏️ แก้เวลา: กันพิมพ์ผิดหลัก (ตรวจระบบข้อ 8) ═════════

def test_override_warns_on_typo_ten_times():
    """30 → 300 นาที (พิมพ์เกินหลัก) ต้องเตือน"""
    assert C.override_sanity_warning(300, 30)


def test_override_warns_when_far_below():
    assert C.override_sanity_warning(20, 180)


def test_override_silent_on_normal_edit():
    """แก้ตามปกติหน้างานต้องไม่เตือน (ไม่งั้นกลายเป็นเตือนหมาป่า)"""
    assert C.override_sanity_warning(90, 60) == ''
    assert C.override_sanity_warning(120, 60) == ''      # 2 เท่าพอดี ยังไม่เตือน
    assert C.override_sanity_warning(45, 60) == ''


def test_override_silent_on_short_cases():
    """เคสสั้น 10 → 25 นาที เป็น 2.5 เท่าก็จริง แต่ห่างกันแค่ 15 นาที = ปกติ"""
    assert C.override_sanity_warning(25, 10) == ''


def test_override_silent_without_ai_value():
    """ไม่รู้ค่า AI = ไม่มีอะไรให้เทียบ ห้ามเดา"""
    assert C.override_sanity_warning(300, None) == ''
    assert C.override_sanity_warning(300, 0) == ''
    assert C.override_sanity_warning('อะไรไม่รู้', 60) == ''


# ═══════════ 4. หน้า login: เทียบรหัส + กันเดา (ข้อ 1-2) ═══════════

def test_pwd_match_basic():
    assert A._pwd_match('secret123', 'secret123') is True
    assert A._pwd_match('secret124', 'secret123') is False
    assert A._pwd_match('', '') is False              # ไม่ตั้งรหัส = ไม่ผ่าน
    assert A._pwd_match('x', None) is False


def test_login_locks_after_max_tries():
    """พลาดครบโควตา → ถูกล็อก และยังไม่ล็อกก่อนหน้านั้น"""
    _fresh_state()
    A._GLOBAL_FAIL_LOG.clear()
    for _i in range(A._LOGIN_MAX_TRY - 1):
        A._login_note_fail()
        assert A._login_lock_left() == 0, f"ล็อกเร็วไปตั้งแต่ครั้งที่ {_i + 1}"
    A._login_note_fail()
    assert 0 < A._login_lock_left() <= A._LOGIN_LOCK_SEC


def test_login_lock_escalates():
    """ยิ่งพลาดซ้ำ ยิ่งล็อกนานขึ้น (แต่ไม่เกินเพดาน)"""
    _fresh_state()
    A._GLOBAL_FAIL_LOG.clear()
    for _ in range(A._LOGIN_MAX_TRY):
        A._login_note_fail()
    first = A._login_lock_left()
    A._login_note_fail()
    second = A._login_lock_left()
    assert second > first
    assert second <= A._LOGIN_LOCK_MAX


def test_login_counter_is_per_session():
    """ตัวนับผูกกับ session — ล้าง session แล้วต้องไม่ค้างล็อกไว้ข้ามคน"""
    _fresh_state()
    A._GLOBAL_FAIL_LOG.clear()
    for _ in range(A._LOGIN_MAX_TRY):
        A._login_note_fail()
    assert A._login_lock_left() > 0
    _fresh_state()
    assert A._login_lock_left() == 0


def test_global_fail_log_counts_across_sessions():
    """ชั้นที่สอง: นับรวมทั้งแอป เพื่อกันคนเปิด session ใหม่หนีตัวนับชั้นแรก"""
    _fresh_state()
    A._GLOBAL_FAIL_LOG.clear()
    A._login_note_fail()
    _fresh_state()                      # เปลี่ยน session แต่ตัวนับรวมต้องยังอยู่
    A._login_note_fail()
    assert A._login_recent_global_fails() >= 2


# ═════════ 5. สิทธิ์ผู้วิจัยหมดอายุเมื่อทิ้งไว้ (ข้อ 5) ═════════

def test_idle_timeout_logs_out_admin():
    _fresh_state()
    import time as _t
    st.session_state['role'] = 'admin'
    st.session_state['authenticated'] = True
    st.session_state['_maint_unlocked'] = True
    st.session_state['_last_activity'] = _t.monotonic() - (A._ADMIN_IDLE_SEC + 5)
    A._enforce_idle_timeout()
    assert st.session_state.get('authenticated') is None
    assert st.session_state.get('role') is None
    assert st.session_state.get('_maint_unlocked') is None
    assert st.session_state.get('_idle_logged_out') is True


def test_idle_timeout_keeps_active_admin():
    _fresh_state()
    import time as _t
    st.session_state['role'] = 'admin'
    st.session_state['authenticated'] = True
    st.session_state['_last_activity'] = _t.monotonic() - 60
    A._enforce_idle_timeout()
    assert st.session_state.get('authenticated') is True


def test_idle_timeout_never_touches_room_screen():
    """จอประจำห้อง/จอรับ-ส่ง เปิดค้างทั้งวันโดยตั้งใจ ห้ามถูกตัดสิทธิ์"""
    import time as _t
    for _role in ('room', 'user'):
        _fresh_state()
        st.session_state['role'] = _role
        st.session_state['authenticated'] = True
        st.session_state['_last_activity'] = _t.monotonic() - (A._ADMIN_IDLE_SEC * 3)
        A._enforce_idle_timeout()
        assert st.session_state.get('authenticated') is True, _role


# ═══════════ 6. ร่องรอยว่าเครื่องไหนกด (ข้อ 3 · ไม่ระบุตัวบุคคล) ═══════════

def test_current_actor_room_screen():
    _fresh_state()
    st.session_state['role'] = 'room'
    st.session_state['room_scope'] = 93
    assert D.current_actor() == ('room', 93)


def test_current_actor_admin_has_no_room():
    _fresh_state()
    st.session_state['role'] = 'admin'
    st.session_state['room_scope'] = 93      # ค่าค้างจากที่อื่นต้องไม่ถูกเก็บ
    assert D.current_actor() == ('admin', None)


def test_current_actor_unknown_when_not_logged_in():
    _fresh_state()
    assert D.current_actor() == (None, None)


def test_current_actor_survives_bad_room_value():
    _fresh_state()
    st.session_state['role'] = 'room'
    st.session_state['room_scope'] = 'ไม่ใช่ตัวเลข'
    assert D.current_actor() == ('room', None)


# ═════════ 7. สุขภาพสายการทำนาย AI (ข้อ 7) ═════════

def test_prediction_health_quiet_when_healthy():
    C._PRED_TALLY.clear()
    for _ in range(50):
        C._tally_prediction(C._PRED_HEALTHY_SOURCE)
    h = C.prediction_health()
    assert h['total'] == 50 and h['fallback_n'] == 0 and h['alert'] is False


def test_prediction_health_alerts_on_fallback_storm():
    """โมเดลโหลดไม่ขึ้นแล้วตกไปใช้ค่าเริ่มต้น 60 นาที = ต้องเตือน"""
    C._PRED_TALLY.clear()
    for _ in range(30):
        C._tally_prediction('default')
    h = C.prediction_health()
    assert h['alert'] is True
    assert h['fallback_pct'] == 100.0
    assert 'แบบจำลองหลัก' in h['message']   # 21 พ.ย. 2026: ข้อความไม่บอกชื่อรุ่นแล้ว


def test_prediction_health_needs_enough_samples():
    """ทำนาย 2 ครั้งแล้วพลาด 1 = 50% แต่ยังสรุปไม่ได้ ห้ามเตือนหมาป่า"""
    C._PRED_TALLY.clear()
    C._tally_prediction(C._PRED_HEALTHY_SOURCE)
    C._tally_prediction('default')
    assert C.prediction_health()['alert'] is False


def test_prediction_health_empty_is_safe():
    C._PRED_TALLY.clear()
    h = C.prediction_health()
    assert h['total'] == 0 and h['alert'] is False


# ═════════ 8. PDPA: mask ก่อนขึ้น snapshot (กติกาข้อ 2 ของโปรเจกต์) ═════════

def test_snapshot_masks_name_hn_and_drops_procnote():
    """snapshot ที่จะขึ้น cloud ต้องไม่มีชื่อเต็ม/HN เต็ม/free text จาก HIS
    (เขียนลงไฟล์ชั่วคราว + DB ปลอม — ดู _isolate_io ด้านบน)"""
    _fresh_state()
    _FAKE_DB.clear()
    assert 'orflow_test_' in P._SNAPSHOT_PATH, "ไฟล์เทสต์ไม่ได้ถูกแยกจากของจริง"
    st.session_state['_board_base_version'] = 0
    c = _case(name='สมชาย ใจดีมาก', hn='1234567',
              procnote='ข้อความอิสระจาก HIS ที่ห้ามขึ้น cloud',
              scrub_nurse='กนกวรรณ มีแก้ว')
    P._save_board_snapshot([c])
    import json
    with open(P._SNAPSHOT_PATH, encoding='utf-8') as f:
        saved = json.load(f)['cases'][0]
    assert 'procnote' not in saved
    assert saved['name'] != 'สมชาย ใจดีมาก'
    assert saved['hn'] != '1234567'
    assert saved['scrub_nurse'] != 'กนกวรรณ มีแก้ว'
    assert c['name'] == 'สมชาย ใจดีมาก'      # ของบนจอต้องไม่ถูกแก้ตาม


# ═════════ 9. 🎬 ธงสาธิตต้องรอด "ปิดเครื่องแล้วล็อกอินใหม่" ═════════
# มุคกี้แจ้ง 12 ส.ค. 2026: เปิดสาธิตไว้ → ปิดเครื่อง → ล็อกอินใหม่ แล้วปุ่มขึ้น
# "🎬 เปิดโหมดสาธิต" ทั้งที่เคสสาธิตยังอยู่บนบอร์ด · กดปุ่มนั้น = โหลดชุดจำลอง
# ใหม่ทับสิ่งที่ผู้ทรงเพิ่งกดเล่นไปทั้งหมด

def test_demo_flag_recovered_after_relogin():
    """session ใหม่ (ธงหาย) + บอร์ดกลางยังเป็นชุดสาธิต → ต้องกู้ธงกลับมาเอง"""
    _fresh_state()
    assert st.session_state.get('_or_demo') is None      # เหมือนเพิ่งล็อกอินใหม่
    restored = [_case(id='D1'), _case(id='D2')]          # _case มี _demo=True
    assert P._sync_demo_flag_from_board(restored, True) is True
    assert st.session_state['_or_demo'] is True


def test_demo_flag_not_set_on_production_instance():
    """ระบบจริงไม่มีปุ่มสาธิต — เคส 🧪 ทดสอบที่อัปโหลดไว้ต้องไม่ปลุกธงสาธิต"""
    _fresh_state()
    assert P._sync_demo_flag_from_board([_case()], False) is False
    assert not st.session_state.get('_or_demo')


def test_demo_flag_not_set_for_real_cases():
    """บอร์ดที่เป็นเคสจริงล้วน (ไม่มีธง _demo) ต้องไม่ถูกมองว่าเป็นชุดสาธิต"""
    _fresh_state()
    real = [_case(id='R1', _demo=False), _case(id='R2', _demo=False)]
    assert P._sync_demo_flag_from_board(real, True) is False
    assert not st.session_state.get('_or_demo')
    assert P._sync_demo_flag_from_board([], True) is False   # บอร์ดว่าง


def test_demo_flag_survives_walkin_case_added_during_demo():
    """แอป DEMO เพิ่มเคส walk-in ระหว่างสาธิตได้ (เคสที่พิมพ์เองไม่มีธง _demo)
    บอร์ดผสมแบบนี้ยังต้องนับเป็นชุดสาธิต ไม่งั้นล็อกอินใหม่แล้วธงหายอีก"""
    _fresh_state()
    mixed = [_case(id='D1'), _case(id='W1', _demo=False, name='เคสแทรก')]
    assert P._sync_demo_flag_from_board(mixed, True) is True
    assert st.session_state['_or_demo'] is True


def test_demo_flag_never_auto_turned_off():
    """ห้ามปิดธงอัตโนมัติ: การปิดสาธิตจะล้างบอร์ดกลางทิ้ง (clear_board_state)
    จอที่ดึงข้อมูลช้ากว่าจะพากันล้างบอร์ดของเครื่องอื่น — ปิดได้จากปุ่ม ⏹️ เท่านั้น"""
    _fresh_state()
    st.session_state['_or_demo'] = True
    for board in ([], [_case(_demo=False)], [_case()]):
        assert P._sync_demo_flag_from_board(board, True) is False   # ไม่ต้องเปิดซ้ำ
        assert st.session_state['_or_demo'] is True, "ธงถูกปิดอัตโนมัติ = อันตราย"


# ═════════ 10. 🎬 ชุดสาธิตค้างนาน = สร้างใหม่ (มุกกี้สั่ง 12 ส.ค. 2026) ═════════
# เคสสาธิตอิงเวลา "ตอนกดเปิด" ทิ้งค้างข้ามชั่วโมงแล้วเคสที่ยังผ่าอยู่จะเลยเวลา
# ทำนายไปไกล → บอร์ดแดงยกแถว ผู้ทรงที่เปิดทีหลังเห็นภาพที่ไม่ใช่ของจริง

def _ago(minutes):
    """เวลาบันทึกล่าสุดแบบ ISO ย้อนหลัง N นาที (รูปแบบเดียวกับ payload จริง)"""
    return (P._now() - timedelta(minutes=minutes)).isoformat()


def test_demo_board_refreshed_when_idle_too_long():
    _fresh_state()
    stale = _ago(P.DEMO_IDLE_RESET_MIN + 5)
    assert P._should_refresh_demo_board([_case()], True, stale, P._now()) is True


def test_demo_board_kept_while_someone_is_using_it():
    """เกณฑ์นับจาก 'การกดปุ่มครั้งล่าสุด' — ใครกำลังใช้อยู่ต้องไม่ถูกรีเซ็ตใส่หน้า"""
    _fresh_state()
    for idle in (0, 5, P.DEMO_IDLE_RESET_MIN - 1):
        assert P._should_refresh_demo_board(
            [_case()], True, _ago(idle), P._now()) is False, f"idle={idle}"


def test_demo_board_refresh_needs_demo_instance_and_demo_cases():
    """ระบบจริง / บอร์ดเคสจริง ห้ามถูกสร้างทับเด็ดขาด (ข้อมูลผู้ป่วยจริงหาย)"""
    _fresh_state()
    stale = _ago(P.DEMO_IDLE_RESET_MIN + 120)
    real = [_case(_demo=False)]
    assert P._should_refresh_demo_board([_case()], False, stale, P._now()) is False
    assert P._should_refresh_demo_board(real, True, stale, P._now()) is False
    assert P._should_refresh_demo_board([], True, stale, P._now()) is False


def test_demo_board_refresh_fails_safe_on_unreadable_time():
    """อ่านเวลาไม่ได้ = ไม่รู้ว่าค้างจริงไหม → ห้ามล้างของใคร"""
    _fresh_state()
    for bad in (None, '', 'เมื่อกี้', '2026-13-45T99:99', 12345):
        assert P._should_refresh_demo_board(
            [_case()], True, bad, P._now()) is False, f"saved_at={bad!r}"
        assert P._demo_board_idle_min(bad, P._now()) is None


def test_demo_idle_min_reads_the_format_the_app_actually_writes():
    """_save_board_snapshot เขียน saved_at = _now().isoformat() (เวลาไทย ไม่มี tzinfo)
    ต้องอ่านกลับมาเป็นจำนวนนาทีได้ตรง — ไม่ใช่ None แล้วไม่รีเซ็ตอะไรเลยตลอดกาล"""
    _fresh_state()
    _FAKE_DB.clear()
    P._save_board_snapshot([_case()])
    import json
    saved_at = json.loads(_FAKE_DB[P._now().date().isoformat()])['saved_at']
    idle = P._demo_board_idle_min(saved_at, P._now() + timedelta(minutes=90))
    assert idle is not None and 89 <= idle <= 91, (saved_at, idle)


def test_demo_idle_min_handles_timestamp_with_timezone():
    """payload ที่ติด timezone มา (บิลด์เก่า/เครื่องอื่น) ต้องเทียบกับ _now() แบบ
    ไม่มี tzinfo ได้ ไม่ใช่ TypeError แล้วเงียบจนบอร์ดไม่มีวันรีเซ็ต"""
    _fresh_state()
    now = P._now()
    assert now.tzinfo is None, "ข้อสมมุติของเทสต์นี้เปลี่ยนไปแล้ว — _now() ไม่ naive"
    from datetime import timezone
    aware = (now - timedelta(minutes=90)).replace(
        tzinfo=timezone(timedelta(hours=7))).isoformat()
    idle = P._demo_board_idle_min(aware, now)
    assert idle is not None and 89 <= idle <= 91, idle


def test_demo_refresh_overwrites_finished_cases_on_central_board():
    """ชุดสาธิตใหม่ต้องเขียนทับของเก่าได้จริง แม้ของเก่าจะเดินไปถึง 'จำหน่าย' แล้ว
    (ด่าน CR-3 ห้ามสถานะถอยหลังต้องไม่บล็อกการสร้างชุดใหม่ทั้งกระดาน —
    เส้นทางนี้ไม่เข้า merge ราย-เคส เพราะ base_version เพิ่ง sync จากตอนโหลด)
    เคสสาธิตจริงไม่มีคีย์ id → คีย์ merge = hn|หัตถการ|เวลานัด"""
    _fresh_state()
    _FAKE_DB.clear()
    old = _case(id=None, status='discharged', actual_duration_min=88)
    old.pop('id')
    P._save_board_snapshot([old])                    # ชุดเก่าอยู่บนบอร์ดกลาง

    _fresh_state()                                   # ผู้ทรงคนใหม่เปิดแอป = session ใหม่
    restored = P._load_board_snapshot()
    assert restored and restored[0]['status'] == 'discharged'
    assert P._should_refresh_demo_board(
        restored, True, _ago(P.DEMO_IDLE_RESET_MIN + 30), P._now()) is True

    new = _case(id=None, status='not_arrived')       # ชุดใหม่ = ทุกเคสกลับไปตั้งต้น
    new.pop('id')
    st.session_state['_board_dirty_ids'] = set()
    P._save_board_snapshot([new])

    import json
    saved = json.loads(_FAKE_DB[P._now().date().isoformat()])['cases']
    assert len(saved) == 1, saved
    assert saved[0]['status'] == 'not_arrived', "ชุดสาธิตใหม่ถูกด่าน CR-3 บล็อก"


# ═══ 11. 🛡️ ถามก่อนสลับสวิตช์สาธิต ถ้ามีเครื่องอื่นออนไลน์ (มุกกี้สั่ง 12 ส.ค. 2026) ═══
# สวิตช์นี้เขียนทับ "บอร์ดกลาง" ที่ทุกจอใช้ร่วมกัน ผู้ทรงที่กดเล่นอยู่คนละเครื่อง
# จะโดนล้าง/รีเซ็ตใส่หน้าโดยไม่รู้ตัว → ไม่มีใครออนไลน์ = กดผ่านเลย มีคน = ถามก่อน

import presence as PR                                # noqa: E402


def _fake_online(*counts_by_kind):
    """แทน presence.counts() ด้วยยอดปลอม (รวมเครื่องที่ถามเองด้วยเสมอ)"""
    PR.counts = lambda: dict(counts_by_kind)


def test_others_online_does_not_count_myself():
    _fresh_state()
    _fake_online(('staff', 3), ('room', 2))
    assert PR.others_online() == 4


def test_others_online_is_zero_when_alone_or_unreadable():
    """อ่าน heartbeat ไม่ได้ = ถือว่าไม่มีใคร (ห้ามขวางการใช้งาน) และห้ามติดลบ"""
    _fresh_state()
    _fake_online(('staff', 1))
    assert PR.others_online() == 0
    _fake_online()
    assert PR.others_online() == 0


def test_demo_switch_goes_through_when_nobody_else_online():
    """อยู่คนเดียว: กดแล้วต้องทำงานทันที ไม่มีขั้นตอนเพิ่ม"""
    _fresh_state()
    _fake_online(('staff', 1))
    assert P._demo_switch_pressed('on', False) is True
    assert P._demo_switch_pressed('off', True) is False
    assert st.session_state.get('_demo_switch_confirm') is None


def test_demo_switch_asks_first_when_others_online():
    """มีเครื่องอื่นอยู่: ยังไม่สลับ แต่ตั้งธงขอยืนยัน + จำจำนวนเครื่องไว้แสดง"""
    _fresh_state()
    _fake_online(('staff', 2), ('room', 1))
    assert P._demo_switch_pressed('off', True) is True, "ปิดไปแล้วทั้งที่ยังไม่ยืนยัน"
    assert st.session_state['_demo_switch_confirm'] == 'off'
    assert st.session_state['_demo_switch_others'] == 2

    _fresh_state()
    _fake_online(('staff', 2))
    assert P._demo_switch_pressed('on', False) is False
    assert st.session_state['_demo_switch_confirm'] == 'on'


def _buttons(*pressed):
    """คุมว่าปุ่มคีย์ไหนถูกกดในรอบนี้ — st_stub ตั้งต้นให้ทุกปุ่มเป็น 'ถูกกด' เสมอ
    ซึ่งใช้ทดสอบกล่องยืนยันไม่ได้ (ต้องแยกให้ออกระหว่างกดยืนยัน/กดยกเลิก/ไม่กดเลย)"""
    st.button = lambda *_a, **_k: _k.get('key') in pressed


def test_demo_switch_confirm_box_states_the_consequence():
    """กล่องยืนยันต้องบอกจำนวนเครื่อง + ผลที่จะเกิดกับ 'ทุกจอ' ไม่ใช่แค่จอตัวเอง"""
    _fresh_state()
    _buttons()                                   # ยังไม่กดปุ่มไหน
    st.session_state['_demo_switch_others'] = 3
    assert P._render_demo_switch_confirm('off', True) is True, "สลับทั้งที่ยังไม่ยืนยัน"
    _warn = ' '.join(st.calls['warning'])
    assert '3' in _warn and 'ทุกจอ' in _warn, _warn

    _fresh_state()
    _buttons()
    st.session_state['_demo_switch_others'] = 2
    P._render_demo_switch_confirm('on', False)
    assert 'ทับบอร์ดของทุกจอ' in ' '.join(st.calls['warning'])


def test_demo_switch_confirm_yes_applies_the_action():
    _fresh_state()
    _buttons('orboard_demo_confirm_yes')
    st.session_state['_demo_switch_confirm'] = 'off'
    st.session_state['_demo_switch_others'] = 2
    assert P._render_demo_switch_confirm('off', True) is False   # ปิดจริง
    assert st.session_state.get('_demo_switch_confirm') is None, "ธงยืนยันค้าง"
    assert st.session_state.get('_demo_switch_others') is None

    _fresh_state()
    _buttons('orboard_demo_confirm_yes')
    assert P._render_demo_switch_confirm('on', False) is True     # เปิดจริง


def test_demo_switch_confirm_cancel_changes_nothing():
    """กดยกเลิก = สถานะเดิมทุกอย่าง + ธงต้องถูกล้าง ไม่งั้นกล่องจะค้างถามซ้ำ"""
    _fresh_state()
    _buttons('orboard_demo_confirm_no')
    st.session_state['_demo_switch_confirm'] = 'off'
    st.session_state['_demo_switch_others'] = 2
    assert P._render_demo_switch_confirm('off', True) is True
    assert st.session_state.get('_demo_switch_confirm') is None
    assert st.session_state.get('_demo_switch_others') is None


def test_demo_switch_survives_broken_presence():
    """presence ใช้ไม่ได้ (DB ล่ม) = ต้องกดได้ตามปกติ ไม่ใช่ค้างหรือ error"""
    _fresh_state()

    def _boom():
        raise RuntimeError("presence ล่ม")

    PR.counts = _boom
    assert P._demo_switch_others_online() == 0
    assert P._demo_switch_pressed('on', False) is True


# ═══ 12. 🎭 PDPA: แอปสาธิตห้ามมีชื่อแพทย์จริง (มุคกี้พบ 12 ส.ค. 2026) ═══
# ช่อง "แพทย์ผ่าตัด" ในฟอร์มเพิ่มเคสเคยดึง DISTINCT surgeon_name จากตาราง cases
# ซึ่งบนแอปสาธิตคือ schema demo ที่มีชื่อแพทย์จริงปนอยู่ → ชื่อจริงโผล่ให้คนนอกเห็น
# กติกาข้อ 6 ของโปรเจกต์: ผู้ทรงคุณวุฒิ/คนนอกได้สิทธิ์ DEMO เท่านั้น

def _as_demo_instance(on=True):
    st.secrets = {'instance_mode': 'demo'} if on else {}


def test_demo_surgeon_list_comes_only_from_demo_pool():
    _fresh_state()
    from demo_cases_data import DEMO_POOL
    _ok = {str(d.get('surgeon') or '').strip() for d in DEMO_POOL}
    got = P._demo_surgeons_by_specialty()
    assert got, "รายชื่อแพทย์สาธิตว่างเปล่า"
    for _spec, _names in got.items():
        for _n in _names:
            assert _n in _ok, f"ชื่อ '{_n}' ไม่ได้มาจากชุดเคสสาธิต"


def test_demo_instance_never_queries_real_case_table():
    """บนแอปสาธิต ต้องไม่แตะตาราง cases เลย — _isolate_io ทำให้ get_conn ระเบิด
    ถ้าเผลอเปิด connection เทสต์นี้จึงจับได้ทันทีว่ามีเส้นทางหลุดไปอ่านของจริง"""
    _fresh_state()
    _as_demo_instance(True)
    try:
        got = P._surgeons_by_specialty()
    finally:
        _as_demo_instance(False)
    assert got == P._demo_surgeons_by_specialty(), "แอปสาธิตไม่ได้ใช้รายชื่อสมมุติ"


def test_demo_instance_refuses_to_unmask_staff_codes():
    """ด่านที่สอง: ต่อให้มีไฟล์ staff_mapping.csv วางอยู่ข้างแอป (เช่นเปิด demo_app.py
    บนเครื่อง รพ.) ระบบสาธิตก็ต้องไม่แปลง SURG_xxx กลับเป็นชื่อจริง
    ปิดที่ _load_mapping จุดเดียว = ปิดครบทุกทางที่แสดงผล"""
    _fresh_state()
    import staff_unmask as SU
    _keep = SU._cache
    try:
        _as_demo_instance(True)
        SU._cache = None
        assert SU._load_mapping() == {}
        assert SU.is_available() is False
        assert SU.unmask('SURG_003') == 'SURG_003', "ระบบสาธิตถอดรหัสเป็นชื่อจริง"
        assert SU.unmask_multi('SURG_003, SURG_011') == 'SURG_003, SURG_011'
    finally:
        _as_demo_instance(False)
        SU._cache = _keep


def test_demo_instance_does_not_download_staff_map():
    """ด่านแรก: แอปสาธิตต้องไม่ดึงทะเบียนชื่อจริงจากฐานข้อมูลมาเขียนไฟล์ตอนบูต
    (_isolate_io ทำให้ get_conn ระเบิด ถ้าเผลอไปดึงจริงเทสต์นี้จะจับได้)"""
    _fresh_state()
    import staff_map_sync as SMS
    try:
        _as_demo_instance(True)
        assert SMS.ensure_staff_mapping() == 'demo-skip'
    finally:
        _as_demo_instance(False)


# 🎭 แพทย์ในชุดสาธิต ต้องเป็นรหัส "แพทย์ A-K" เท่านั้น (มุกกี้สั่ง 26 ต.ค. 2026
# ตามผล IRB conditional approve ข้อ 14: ชื่อบุคคลในระบบสาธิต/คู่มือต้องระบุตัวตนไม่ได้)
# ชุดก่อนหน้า 12 ส.ค. 2026 = ชื่อตัวละครวรรณคดี (ชูใจ=A มานี=B วีระ=C ปิติ=D ฟ้าลั่น=E
# โกมินทร์=F มานะ=G สุดสาคร=H พิมพิลาลัย=I ก้านกล้วย=J เจ้าหญิง=K)
# ⛔ รายชื่อนี้คือด่านสุดท้ายกันชื่อจริงหลุดเข้า DEMO_POOL — ถ้าจะเพิ่มแพทย์สาธิต
#    ต้องมาเพิ่มรหัสที่นี่ด้วย จะได้มีคนตรวจซ้ำเสมอว่าไม่ใช่ชื่อคนจริง
_DEMO_SURGEON_WHITELIST = {f'แพทย์ {_ch}' for _ch in 'ABCDEFGHIJK'}


def test_demo_surgeon_names_are_fictional_only():
    """กันวันหลังมีคนเผลอเอาชื่อแพทย์จริงใส่ DEMO_POOL แล้วไม่มีอะไรเตือน"""
    _fresh_state()
    for _spec, _names in P._demo_surgeons_by_specialty().items():
        for _n in _names:
            assert _n in _DEMO_SURGEON_WHITELIST, f"ชื่อ '{_n}' ไม่อยู่ในรายชื่อสมมุติที่อนุมัติ"


def test_demo_surgeon_names_are_unique_per_code():
    """แพทย์สาธิตแต่ละรหัส SURG_ ต้องมีชื่อไม่ซ้ำกัน — คนละรหัสคือคนละคน
    (คนละประวัติ คนละค่าทำนายของ AI) ถ้าชื่อซ้ำ บอร์ดจะดูเหมือนหมอคนเดียวอยู่ 2 ห้อง"""
    _fresh_state()
    from demo_cases_data import DEMO_POOL
    by_code = {}
    for d in DEMO_POOL:
        _c, _n = d.get('surgeon_code'), str(d.get('surgeon') or '').strip()
        if _c:
            assert by_code.setdefault(_c, _n) == _n, f"รหัส {_c} มีหลายชื่อ"
    _names = list(by_code.values())
    assert len(set(_names)) == len(_names), "มีชื่อแพทย์สาธิตซ้ำกันข้ามรหัส"


# ═══════════ 8. 🔔 ระบบคิวถัดไป/กระดิ่ง (call_queue · rev.3 13 ส.ค. 2026) ═══════════
# จอรับ-ส่ง: แถบบอกเวลา "ตามผู้ป่วยมารอ" (AI ล้วน ไม่มีปุ่ม/ไม่มีแก้มือ) ·
# จอห้อง: กระดิ่ง 🔔 = เรียกมารอได้เลย (สัญญาณขึ้นจอรับ-ส่ง) — เทสต์ logic ล้วน

import call_queue as Q                             # noqa: E402

_T0 = datetime(2026, 8, 13, 10, 0)                 # "ตอนนี้" คงที่ของชุดเทสต์นี้


def _call_cases():
    """ห้อง 92: เคสกำลังผ่า (เข้า 09:00 ทำนาย 60) + คิว 2 ยังไม่มา + คิว 3 ยังไม่มา"""
    cur = _case(id='CUR', room=92, status='in_or', ororder=1,
                time_entered_or=datetime(2026, 8, 13, 9, 0), effective_min=60)
    n2 = _case(id='N2', room=92, status='not_arrived', ororder=2,
               effective_min=45)
    n3 = _case(id='N3', room=92, status='not_arrived', ororder=3,
               effective_min=30)
    return [cur, n2, n3]


def test_call_next_case_picks_smallest_order():
    """คิวถัดไปของห้อง = เคส 'ยังไม่มา' ที่เลขคิวเล็กสุด (ไม่ใช่เคสกำลังผ่า)"""
    cases = _call_cases()
    nxt = Q.next_call_case(cases, 92)
    assert nxt is not None and nxt['id'] == 'N2'


def test_call_suggested_matches_board_formula():
    """สูตรเดียวกับบรรทัด 'เรียกคิวถัดไป ~' บนบอร์ด: เข้า 09:00 + 60 นาที
    + เตรียมห้อง 15 - เผื่อเดินทาง 30 = 09:45"""
    cases = _call_cases()
    dt = Q.suggested_call_dt(cases, cases[1], _T0, {})
    assert dt == datetime(2026, 8, 13, 9, 45), dt


def test_call_suggested_chains_cases_ahead():
    """คิว 3 ต้องรอคิว 2 ผ่าเสร็จก่อน: ออก 10:00 → (เตรียม 15 + คิว 2 ใช้ 45)
    → ออก 11:00 → +15 -30 = เรียก 10:45"""
    cases = _call_cases()
    dt = Q.suggested_call_dt(cases, cases[2], _T0, {})
    assert dt == datetime(2026, 8, 13, 10, 45), dt


def test_call_room_free_suggests_now():
    """ห้องว่างและไม่มีเคสคั่น = เรียกได้เลย (คืนเวลาปัจจุบัน)"""
    n = _case(id='N1', room=93, status='not_arrived', ororder=1)
    assert Q.suggested_call_dt([n], n, _T0, {}) == _T0


def test_call_skips_unqueued_tf_manual_emergency():
    """เคสไม่ได้จัดคิว (TF / Manual 99 / ฉุกเฉิน) ไม่ถูกเลือกเป็นคิวถัดไป —
    ตาม wireframe: แถวเรียกคิวว่าง"""
    tf = _case(id='TF', room=92, status='not_arrived', ororder=2, is_tf=True)
    manual = _case(id='M', room=92, status='not_arrived', ororder=99)
    emer = _case(id='E', room=92, status='not_arrived', ororder=3,
                 is_emergency=True)
    assert Q.next_call_case([tf, manual, emer], 92) is None


def test_call_distrusts_duplicate_orders():
    """เลขคิวซ้ำในห้อง (HIS ยังไม่จัดคิวจริง) = ไม่โชว์เรียกคิวทั้งห้อง —
    กติกาเดียวกับป้าย 🔒 ล็อคคิว"""
    a = _case(id='A', room=92, status='not_arrived', ororder=1)
    b = _case(id='B', room=92, status='not_arrived', ororder=1)
    assert Q.next_call_case([a, b], 92) is None


def test_call_map_returns_case_and_ai_time():
    """next_call_map = {ห้อง: (เคสคิวถัดไป, เวลาที่ AI แนะนำ)} — rev.3 ไม่มี
    override เวลาบนแถบเป็นค่า AI ล้วน ขยับตามสถานการณ์เอง"""
    cases = _call_cases()
    room92 = Q.next_call_map(cases, _T0, {})[92]
    assert room92[0]['id'] == 'N2'
    assert room92[1] == datetime(2026, 8, 13, 9, 45)


def test_apply_call_once_only():
    """กดเรียกซ้ำ (สองจอกดพร้อมกัน) ครั้งที่สองต้องไม่ทับเวลาแรก"""
    c = _case(id='N2', status='not_arrived')
    assert Q.apply_call(c, _T0, 'room:92', planned_hhmm='09:45')
    assert c['call_time'] == _T0 and c['call_from'] == 'room:92'
    assert c['call_planned_hhmm'] == '09:45'
    assert not Q.apply_call(c, _T0 + timedelta(minutes=5), 'board')
    assert c['call_time'] == _T0          # เวลาแรกอยู่ครบ


def test_apply_undo_call_sets_flag():
    """↩️ ยกเลิกเรียก: ล้างเวลา + ตั้งธง call_undone (กัน merge ดึงคืน)"""
    c = _case(id='N2', status='not_arrived')
    Q.apply_call(c, _T0, 'board')
    assert Q.apply_undo_call(c)
    assert c['call_time'] is None and c['call_undone'] is True
    assert not Q.apply_undo_call(c)       # ไม่มีอะไรให้ยกเลิกแล้ว


def test_merge_keeps_call_from_other_machine():
    """เครื่องที่ถือ snapshot เก่า (ไม่เห็นการเรียก) เซฟทับ — เวลาเรียกที่จอห้อง
    กดไว้ต้องไม่หาย (การเรียกเดินหน้าอย่างเดียว เหมือนขั้นของเคส)"""
    mine = _case(id='N2', status='not_arrived')
    theirs = _case(id='N2', status='not_arrived',
                   call_time={'__dt__': '2026-08-13T10:05:00'},
                   call_from='room:92', call_planned_hhmm='09:45')
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert not blocked
    assert out['call_time'] == {'__dt__': '2026-08-13T10:05:00'}
    assert out['call_from'] == 'room:92'


def test_merge_respects_intentional_call_undo():
    """แต่ถ้าเครื่องนี้เพิ่งกด ↩️ ยกเลิกการเรียกเอง (call_undone) —
    merge ต้องไม่ดึงเวลาเรียกจากเครื่องอื่นกลับมา (เจตนาคนชนะ)"""
    mine = _case(id='N2', status='not_arrived', call_time=None,
                 call_undone=True)
    theirs = _case(id='N2', status='not_arrived',
                   call_time={'__dt__': '2026-08-13T10:05:00'},
                   call_from='room:92')
    out, _ = P._merge_case_no_regress(mine, theirs)
    assert out.get('call_time') is None


def test_merge_call_forward_survives_phase_merge():
    """เครื่องเก่าแก้เวลาผ่าตัดของเคสที่เครื่องอื่นทั้งรับเข้า+เคยเรียกไว้ —
    ทั้งขั้นของเคส (holding_pre) และเวลาเรียก ต้องคงของล่าสุดไว้คู่กัน"""
    mine = _case(id='N2', status='not_arrived', user_override_min=50)
    theirs = _case(id='N2', status='holding_pre',
                   time_arrived_holding={'__dt__': '2026-08-13T10:20:00'},
                   call_time={'__dt__': '2026-08-13T10:05:00'},
                   call_from='board')
    out, blocked = P._merge_case_no_regress(mine, theirs)
    assert blocked and out['status'] == 'holding_pre'
    assert out['user_override_min'] == 50          # สิ่งที่เราแก้ยังอยู่
    assert out['call_time'] == {'__dt__': '2026-08-13T10:05:00'}


# 🎓 โหมดสอนการใช้ + ชื่อเคสสาธิตรุ่น 16 พ.ย. 2026 (มุกกี้สั่ง หลัง try out คนแรก)
def _tut_cases():
    return [{'_demo': True, 'hn': '99000002', 'status': 'not_arrived'},
            {'_demo': True, 'hn': '…0008', 'status': 'not_arrived'},
            {'_demo': True, 'hn': '99000016', 'status': 'in_or'}]


def test_tutorial_waits_for_user_every_step():
    """🎮 รอบ 2 (16 พ.ย. 2026): ทำสำเร็จแล้วก็ไม่ข้ามขั้นเอง การ์ดเปลี่ยนเป็น 'done' รอผู้ใช้กดไปต่อ"""
    cs = _tut_cases()
    assert P.tutorial_view(1, 'board', cs)['mode'] == 'look'
    v = P.tutorial_view(2, 'board', cs)
    assert v['mode'] == 'do' and v['btn'] == 'รับเข้า' and not v['next']
    cs[0]['status'] = 'in_or'                    # รับเข้า + เข้าห้อง ไปแล้ว
    assert P.tutorial_step(2, cs) == 2           # ยังอยู่ขั้นเดิม ไม่ผ่านรวด
    v = P.tutorial_view(2, 'board', cs)
    assert v['mode'] == 'done' and v['next'] == 'ไปขั้นถัดไป' and not v['btn']
    # 🧹 23 พ.ย. 2026: ตัดขั้น เปลี่ยนคิวถัดไป ออก → ขั้น 4 = กดเสร็จ
    assert P.tutorial_view(4, 'board', cs)['mode'] == 'do'
    assert P.tutorial_view(4, 'board', cs)['btn'] == 'เสร็จ'
    cs[0]['status'] = 'holding_post'
    assert P.tutorial_view(4, 'board', cs)['mode'] == 'done'
    assert P.tutorial_step(99, cs) == P._TUT_N + 1


def test_tutorial_points_to_the_right_page():
    """ขั้นที่ทำอีกหน้า การ์ดต้องบอกให้กดแท็บนั้น และไม่มีปุ่มไปต่อจนกว่าจะไปถึง"""
    cs = _tut_cases()
    # 🔀 รอบ 4: ขั้น 1-5 อยู่หน้า ตารางผ่าตัด ทั้งหมด แล้วค่อยไป ภาพรวมวันนี้ (6) สถิติย้อนหลัง (7)
    assert all(P.tutorial_view(k, 'board', cs)['mode'] != 'goto' for k in range(1, 5))
    v = P.tutorial_view(5, 'board', cs)
    assert v['mode'] == 'goto' and v['tab'] == 'ภาพรวมวันนี้' and not v['next']
    assert P.tutorial_view(5, 'today', cs)['next']
    assert P.tutorial_view(6, 'today', cs)['tab'] == 'สถิติย้อนหลัง'
    assert P.tutorial_view(6, 'history', cs)['mode'] == 'look'
    assert P.tutorial_view(7, 'board', cs)['btn'] == '⋯'
    assert P.tutorial_view(7, 'today', cs)['tab'] == 'ตารางผ่าตัด'


def test_tutorial_tour_comes_before_practice():
    """🧭 รอบ 5: ขั้น 0 = แนะนำระบบ เดินทีละป้าย ป้ายสุดท้ายพาเข้าการฝึกกด"""
    assert P.tutorial_step(0, _tut_cases()) == 0
    n = len(P._TUT_TOUR)
    assert P.tutorial_tour_view(0, 'board')['next'] == 'ถัดไป'
    assert P.tutorial_tour_view(n - 1, 'board')['next'] == 'เริ่มฝึกกด'
    assert P.tutorial_tour_view(99, 'board')['next'] == 'เริ่มฝึกกด'      # เกินช่วง = ป้ายสุดท้าย
    assert P.tutorial_tour_view(2, 'today')['tab'] == 'ตารางผ่าตัด'       # อยู่ผิดหน้า = ชี้กลับ
    assert all('—' not in t + x for t, x, _g in P._TUT_TOUR)


def test_tutorial_overview_page_explains_sections_first():
    """🗂️ รอบ 6: ขั้นดูภาพรวมของวัน ต้องอธิบาย 3 ส่วนของหน้าก่อน แล้วจึงขึ้นโจทย์"""
    heads = [P.tutorial_sub_view(5, k)['head'] for k in range(3)]
    assert heads == ['แจ้งเตือน', 'สถานการณ์ห้องผ่าตัด', 'ตัวเลขของวัน']
    assert P.tutorial_sub_view(5, 3) is None and P.tutorial_sub_view(2, 0) is None


def test_tutorial_ignores_non_demo_cases():
    """เคสจริงที่ HN ลงท้ายเหมือนกัน ต้องไม่ทำให้ขั้นของโหมดสอนถือว่าทำสำเร็จ"""
    cs = [{'hn': '560000002', 'status': 'in_or'}]
    assert P.tutorial_view(2, 'board', cs)['mode'] == 'do'


def test_tutorial_steps_match_intro_count():
    assert P._TUT_N == 6 and all(len(x) == 3 for x in P.TRYOUT_STEPS)
    assert set(P._TUT_CASE) | set(P._TUT_PAGE) == set(range(1, 7))


def test_mask_keeps_numeric_surname_of_demo_names():
    """ชื่อสาธิต 'สมบัติ 10' ต้องไม่ถูกย่อเป็น 'สมบัติ 1.' (จะซ้ำกับ 11-19) · ชื่อจริงยังย่อเหมือนเดิม"""
    assert D.mask_patient_name('สมบัติ 10') == 'สมบัติ 10'
    assert D.mask_patient_name('สมชาย 2') == 'สมชาย 2'
    assert D.mask_patient_name('นางสาว ญาณิศา สุทธิบูรณ์') == 'น.ส. ญาณิศา ส.'


def test_demo_patient_names_are_name_plus_number():
    """ชื่อผู้ป่วยสาธิตต้องเป็น ชื่อสมมติ + เลข ตรงกับ 2 หลักท้ายของ HN ปลอม
    (ยกเว้นเคส 16 ที่ตั้งใจให้ชื่อซ้ำกับเคส 3 ไว้สาธิตป้ายชื่อซ้ำ)"""
    import re as _re
    from demo_cases_data import DEMO_POOL
    for d in DEMO_POOL:
        m = _re.fullmatch(r'[ก-๙]+ (\d{1,2})', d['name'])
        assert m, f"ชื่อ '{d['name']}' ไม่ใช่รูปแบบ ชื่อ + เลข"
        if d['hn'] != '99000016':
            assert int(m.group(1)) == int(d['hn'][-2:]), d['name']


# ═══ 🚀 หน้าตาชุด try out ยกขึ้นระบบจริง (มุกกี้สั่ง 20 พ.ย. 2026) ═══
# สวิตช์เดียว ui_theme.tryout_ui : ระบบจริงเปิดเป็นค่าเริ่มต้น ถอยได้ด้วย ui_tryout=false
# แอป DEMO เปิดเสมอ · ของเฉพาะ DEMO (ปุ่มสาธิต โหมดสอน) ต้องไม่หลุดมาระบบจริง

def test_tryout_ui_switch_defaults_on_and_can_roll_back():
    import ui_theme as U
    import tracking_board as TB
    try:
        st.secrets = {}
        assert U.tryout_ui() is True, "ระบบจริงไม่ตั้ง secrets ต้องได้หน้าตาชุด try out"
        assert TB._minimal_board() and TB._quiet_overrun()
        st.secrets = {'ui_tryout': 'false'}
        assert U.tryout_ui() is False, "ui_tryout=false ต้องถอยกลับหน้าตาเดิมได้"
        assert not TB._minimal_board() and not TB._quiet_overrun()
        st.secrets = {'instance_mode': 'demo', 'ui_tryout': 'false'}
        assert U.tryout_ui() is True, "แอป DEMO ต้องเปิดเสมอ"
    finally:
        st.secrets = {}


def test_production_tutorial_is_point_only_tour_on_board():
    """🎓 23 พ.ย. 2026 (มุกกี้สั่ง): ระบบจริงไม่มีโหมดสอนแล้ว ทุกหน้า แม้ _tut_on ค้างเป็น True
    (เดิม 20 พ.ย. มีแบบชี้ปุ่มเฉพาะหน้า ตารางผ่าตัด · ตัว logic tutorial_prod_view ยังเก็บไว้ จึงยังตรวจต่อ)"""
    _fresh_state()
    st.secrets = {}
    cs = [_case(id='A', status='not_arrived', room=91, or_room_assigned=91, _demo=False),
          _case(id='B', status='not_arrived', room=91, or_room_assigned=91, _demo=False),
          _case(id='C', status='in_or', room=92, or_room_assigned=92, _demo=False)]
    st.session_state['patient_cases'] = cs
    for _v in (False, 'ask', None, True):
        st.session_state['_tut_on'] = _v
        for _pk in ('board', 'today', 'history'):
            assert P.render_tutorial(_pk, cs) == (None, '')
    assert st.session_state['_tut_on'] is False, "ค่าค้างต้องถูกล้าง กันปุ่มบนจอถูกล็อก"
    # ไล่ทุกป้าย : เป้าต้องเป็นเคสที่สถานะตรงกับปุ่มที่ชี้
    seen_btn = []
    for i in range(len(P._TUT_PROD)):
        v = P.tutorial_prod_view(i, cs)
        seen_btn.append(v['btn'])
        if v['btn'] == 'รับเข้า':
            assert v['case']['status'] == 'not_arrived'
        if v['btn'] == 'เสร็จ':
            assert v['case'] is cs[2]
        if v['btn'] == 'คิวถัดไป':
            assert v['case'] is cs[1], "ต้องชี้เคสที่ไม่ใช่เคสแรกของห้อง"
        if v['btn'] == 'เข้าห้อง':
            assert v['case'] is None and v['miss'], "ไม่มีเคสรอผ่าตัด ต้องบอกว่าไม่มีแถวให้ชี้"
        assert '—' not in v['title'] + v['text'] and 'ฝึกกด' not in v['text']
    assert seen_btn.count('รับเข้า') == 1 and '⋯' in seen_btn


def test_data_analysis_gate_is_fail_closed_and_admin_can_open():
    """🔬 แท็บ Data analysis : เปิดด้วยรหัสเฉพาะหรือรหัสผู้ดูแลระบบ (มุกกี้สั่ง 22 พ.ย. 2026)
    ไม่ตั้งทั้งสองรหัส = ปิดสนิท · รหัสหน่วยงานเปิดไม่ได้ · เข้าระบบด้วยรหัสผู้ดูแลแล้วเห็นเลย"""
    import data_analysis as DA
    _fresh_state()
    _orig = DA._admin_pin
    try:
        st.secrets = {}
        DA._admin_pin = lambda: ''
        assert DA.code_configured() is False and DA.check_code('') is False
        assert DA.check_code('1234') is False
        st.secrets = {'analysis_code': 'หัวหน้า-2569', 'app_password': '5555'}
        DA._admin_pin = lambda: '9999'
        assert DA.code_configured() is True
        assert DA.check_code('') is False and DA.check_code('5555') is False
        assert DA.check_code(' หัวหน้า-2569 ') is True and DA.check_code('9999') is True
        st.session_state['role'] = 'user'
        st.session_state['authenticated'] = True
        assert DA.is_unlocked() is False, "รหัสหน่วยงานไม่เปิดแท็บนี้"
        st.session_state['role'] = 'admin'
        assert DA.is_unlocked() is True, "เข้าระบบด้วยรหัสผู้ดูแลแล้วเห็นเนื้อหาเลย"
    finally:
        st.secrets = {}
        DA._admin_pin = _orig
        st.session_state.pop('role', None)
        st.session_state.pop('authenticated', None)


def test_data_analysis_nurse_names_short_and_benner():
    """👩‍⚕️ 3 การ์ด Data analysis (22 พ.ย. 2026) : ยศเปลี่ยนยังเป็นคนเดียวกัน · ชื่อต้น + อักษรแรกนามสกุล ·
    ปีงบเริ่ม ต.ค. · Novice = เคสแรกอยู่ในปีงบนั้นและไม่เคยพบก่อนหน้า · อันดับเคสกับเวลาแยกกัน · เคสจบหลัง 16:30"""
    import pandas as pd
    import data_analysis as DA
    assert DA.full_key('พ.ต.ท.หญิงสมใจ ใจดี') == DA.full_key('ร.ต.อ.หญิงสมใจ  ใจดี') == 'สมใจ ใจดี'
    assert DA.short_name('สมใจ ใจดี') == 'สมใจ ใ.' and DA.short_name('สมใจ ใ.') == 'สมใจ ใ.'
    assert DA.full_key('SCRUB_012') == '' and DA.full_key('resident A') == ''
    assert DA.fy_of(pd.Timestamp('2025-09-30')) == 2568 and DA.fy_of(pd.Timestamp('2025-10-01')) == 2569
    rows, cid = [], 0
    for d in pd.date_range('2024-10-01', '2026-09-30', freq='D'):
        cid += 1
        new = d >= pd.Timestamp('2025-11-01')
        rows.append(dict(case_id=cid, op_date=d.strftime('%Y-%m-%d'), procedure_name='LC', division_code=1,
                         scrub_nurse='น.ส.ดาว เด่น' if new else 'พ.ต.ท.หญิงสมใจ ใจดี',
                         circ_nurse='นางสาวมาลี รักงาน', actual_duration_min=120 if new else 60,
                         in_or_at=d.strftime('%Y-%m-%d') + ' 15:00:00',
                         op_end_at=d.strftime('%Y-%m-%d') + (' 17:00:00' if new else ' 16:00:00')))
    rows += [dict(case_id=10 ** 6 + i, op_date='2026-05-01', procedure_name='X', division_code=1,
                  scrub_nurse='ชั่วคราว ผ่านมา', circ_nurse='', actual_duration_min=60,
                  in_or_at=None, op_end_at=None) for i in range(3)]
    C, L = DA.prep(pd.DataFrame(rows), {'1': 'ศัลยกรรมทั่วไป'})
    assert set(C['fy']) == {2568, 2569}
    assert 'ชั่วคราว ผ่านมา' not in DA.active_keys(L, 2569), "ชื่อที่พบไม่ถึง 30 เคสต้องถูกตัด"
    # 🐣 22 พ.ย. 2026 (มุกกี้สั่ง): น้องใหม่ = น้อยกว่า 1 ปีนับจากเคสแรก ไม่ตัดที่ 30 เคส เริ่มปีงบ 2568
    nv_all = DA.novices(L, 2569)
    assert [n['key'] for n in nv_all] == ['ดาว เด่น', 'ชั่วคราว ผ่านมา'], nv_all
    nv = nv_all[:1]
    assert DA.novices(L, 2568) == [], "ปีงบแรกของข้อมูลหาน้องใหม่ไม่ได้"
    _old = pd.DataFrame([dict(key=k, role='scrub', case_id=i, date=pd.Timestamp(d), fy=DA.fy_of(pd.Timestamp(d)),
                              dur=60, div='x', proc='LC')
                         for i, (k, d) in enumerate([('เก่า ก.', '2021-02-01'), ('เก่า ก.', '2025-01-05'),
                                                     ('กลาง ข.', '2023-03-01'), ('ใหม่ ค.', '2024-11-01'),
                                                     ('ใหม่ ค.', '2025-10-31'), ('ใหม่ ค.', '2025-11-02')])])
    assert DA.novices(_old, 2566) == [] and DA.novices(_old, 2567) == [], "สถิติน้องใหม่เริ่มที่ปีงบ 2568"
    _n68 = DA.novices(_old, 2568)
    assert [n['key'] for n in _n68] == ['ใหม่ ค.'], "คนที่มีชื่อตั้งแต่ปี 64 ไม่ใช่น้องใหม่"
    assert _n68[0]['cases'] == 2, "นับเฉพาะ 365 วันแรกจากเคสแรก"
    noy = DA.nurse_of_year(L, 2569)
    assert noy['scrub']['cases'][0]['key'] == noy['scrub']['hours'][0]['key'] == 'ดาว เด่น'
    assert noy['scrub']['cases'][1]['key'] == 'สมใจ ใจดี' and 'score' not in noy['scrub']['cases'][0]
    D = DA.deep(C, L, 2569, [n['key'] for n in nv])
    assert D['per'].loc['ดาว เด่น', 'late_pct'] == 100 and D['per'].loc['สมใจ ใจดี', 'late_pct'] == 0
    assert D['pairs'][0]['top3'][0][0] == 'มาลี รักงาน'
    # 🔀 22 พ.ย. 2026 (มุกกี้สั่ง): ตารางสาขาแยกหน้าที่ และรายคนถึงระดับหัตถการ
    assert (D['mx_scrub'] + D['mx_circ']).equals(D['mx']), "scrub + circulate ต้องเท่ากับตารางรวม"
    assert D['mx_circ'].loc['มาลี รักงาน'].sum() == D['mx'].loc['มาลี รักงาน'].sum()
    NP = DA.nurse_procs(L, 2569, 'ดาว เด่น')
    assert list(NP['proc']) == ['LC'] and NP.loc[0, 'circ'] == 0 and NP.loc[0, 'scrub'] == NP.loc[0, 'total'] > 0
    assert DA.nurse_procs(L, 2569, 'ไม่มี ตัวตน').empty
    T = DA.trends(C, L, 2569, [n['key'] for n in nv])
    assert len(T['common']) == 12 and T['ramp'][0]['scrub'] > 0


def test_data_analysis_room_utilization_formula():
    """🏥 การ์ดห้องผ่าตัดและหัตถการ (มุกกี้สั่ง 22 พ.ย. 2026) : Utilization = นาทีในช่วง 08:00-16:00
    ÷ (วันที่ห้องมีเคส × 480) · ไม่นับเสาร์อาทิตย์ · เวลาพักห้องนับเฉพาะ 1-90 นาที"""
    import pandas as pd
    import data_analysis as DA
    def _c(i, d, room, a, b, dur, proc='LC', div=1):
        return dict(case_id=i, op_date=d, procedure_name=proc, division_code=div, room_no=room,
                    actual_duration_min=dur, in_or_at=f'{d} {a}:00', op_end_at=f'{d} {b}:00')
    raw = pd.DataFrame([
        _c(1, '2026-06-01', 93, '09:00', '12:00', 180),     # จันทร์ : 180 นาที
        _c(2, '2026-06-01', 93, '13:00', '17:00', 240),     # นับถึง 16:00 = 180 นาที · พักห้อง 60 นาที
        _c(3, '2026-06-02', 93, '07:00', '09:00', 120),     # นับตั้งแต่ 08:00 = 60 นาที
        _c(4, '2026-06-06', 93, '09:00', '15:00', 360),     # เสาร์ : ไม่นับ
        _c(5, '2026-06-02', 94, '08:00', '16:00', 480),     # เต็มวัน = 100%
    ])
    O = DA.ops_prep(raw, {'1': 'ศัลยกรรมทั่วไป'})
    U = DA.room_usage(O, 2569)
    r93 = next(r for r in U['rooms'] if r['room'] == 93)
    r94 = next(r for r in U['rooms'] if r['room'] == 94)
    assert r93['days'] == 2 and abs(r93['util'] - (360 + 60) / 960 * 100) < 1e-6, r93
    assert r93['turn_med'] == 60 and r93['turn_n'] == 1
    assert abs(r94['util'] - 100) < 1e-6 and U['days'] == 3
    assert DA.room_usage(O, 2568)['util'] is None
    P, n = DA.proc_spread(O, 2569, min_n=3)
    assert n == 1 and P[0]['n'] == 5 and P[0]['q25'] <= P[0]['med'] <= P[0]['q75']
    W = DA.div_workload(O, 2569)
    assert W['divs'][0]['cases'] == 5 and abs(W['divs'][0]['hours'] - 23) < 1e-6 and W['divs'][0]['pct'] is None


def test_research_seed_on_upload_is_scoped_and_idempotent():
    """🌱 23 พ.ย. 2026 (มุกกี้สั่ง อัปโหลดแล้วเริ่มบันทึกเลย): seed_cases สร้างแถวเฉพาะเคสในขอบเขตวิจัย
    พร้อมค่าทำนาย · เรียกซ้ำไม่สร้างซ้ำ · ไม่แปลงรหัสแพทย์ที่เป็นรหัสอยู่แล้ว · ใช้ฐานชั่วคราวเท่านั้น"""
    import tempfile, sqlite3
    import research_log as RL
    tmp = os.path.join(tempfile.mkdtemp(prefix='orflow_test_'), 't.db')
    # 🐛 23 พ.ย. 2026: เดิมใช้ db_connection.get_connection(tmp) ซึ่งโหมด supabase ไม่สนพาธ
    #    → เทสต์นี้เขียนแถวปลอม c1/c5 ลง orsurg.research_case_log จริง · ใช้ sqlite3 ตรง ๆ แทน
    #    และบังคับโหมด SQLite เฉพาะระหว่างเทสต์ (_table_columns เลือกคำสั่งตาม IS_POSTGRES)
    def get_connection(*_a, **_k):
        return sqlite3.connect(tmp, timeout=10)
    _old_conn, _old_actor, _old_pg = D.get_conn, D.current_actor, D.IS_POSTGRES
    D.get_conn = get_connection
    D.current_actor = lambda: ('admin', None)
    D.IS_POSTGRES = False
    try:
        def _c(i, **k):
            c = dict(id=f'c{i}', hn=f'{i}{i}{i}', hn_hash=RL.hn_hash(f'{i}{i}{i}'), procedure='LC',
                     surgeon='SURG_012', room=93, sched_hour=9, sched_min=0, case_type='Elective',
                     ai_predicted_min=90, predicted_range=(60, 120))
            c.update(k)
            return c
        cases = [_c(1), _c(2, is_emergency=True), _c(3, sched_hour=16), _c(4, _demo=True), _c(5, is_tf=True, sched_hour=23, sched_min=55)]
        assert RL.seed_cases(cases, log_date='2026-11-20') == 2, "เข้าเกณฑ์เฉพาะ elective ในเวลา และ TF"
        assert RL.seed_cases(cases, log_date='2026-11-20') == 0, "เรียกซ้ำต้องไม่สร้างแถวซ้ำ"
        conn = get_connection(tmp)
        rows = [tuple(r) for r in conn.execute(
            "SELECT case_ref, surgeon_code, pred_ai_min, pred_lo, pred_hi, entered_or_at, hn_hash "
            "FROM research_case_log ORDER BY case_ref").fetchall()]
        conn.close()
        assert [r[0] for r in rows] == ['c1', 'c5'] and rows[0][1] == 'SURG_012'
        assert rows[0][2:6] == (90, 60, 120, None) and rows[0][6] == RL.hn_hash('111')
    finally:
        D.get_conn, D.current_actor, D.IS_POSTGRES = _old_conn, _old_actor, _old_pg


# ═════════ 15. ตัวอ่านตารางผ่าตัด CSV จาก HIS (22 พ.ย. 2026) ═════════
# บั๊กที่เจอจากไฟล์ HIS จริงก่อนใช้งาน : (ก) ช่องที่มี comma ทำคอลัมน์เลื่อน แพทย์หาย 6.4% ของเคส
# (ข) ไฟล์ชุดใหม่เขียนวันที่ เดือน/วัน/ปี วันที่ 1-12 สลับวันกับเดือน (ค) UTF-8 ถูกถอดเป็น UTF-16 ได้ตัวขยะ
# (ง) ใบประเมินวิสัญญีเรียงวันที่แบบข้อความ ใบเก่าทับใบใหม่

_CSV_HEAD = ('hn,reqdate,division,orroom,ororder,estmtime,dspname,brthdate,opedate,age,'
             'icd9cm_name,icd10_name,surgstfnm,procnote,reqward,rgtward,optypenm')


def _csv_case_rows():
    return [
        _CSV_HEAD,
        '9000001,10/28/2026 00:00:00,1,93,1,90000,นาย ทดสอบ หนึ่ง,3/25/1970 00:00:00,11/5/2026 00:00:00,56,'
        '"LC, IOC","GALLSTONE, CBD STONE",นพ.สมมติ ระบบ,"note, with comma",W5,,ELECTIVE',
        '9000002,11/2/2026 00:00:00,5,95,2,0,นาง ทดสอบ สอง,12/30/1960 00:00:00,11/5/2026 00:00:00,66,'
        'TURP,BPH,นพ.สมมติ สอง,,,,ELECTIVE',
    ]


def _parse_csv(text, enc):
    import io
    up = io.BytesIO(text.encode(enc))
    up.name = 'sched.csv'
    keep = A.predict_surgical_time
    A.predict_surgical_time = lambda *a, **k: {'predicted_min': 60, 'confidence': 'ต่ำ',
                                               'method': 'test', 'source': 'test'}
    try:
        return A.parse_schedule_csv_to_cases(up)
    finally:
        A.predict_surgical_time = keep


def test_csv_quoted_comma_keeps_columns():
    """ช่องหัตถการ/วินิจฉัย/หมายเหตุที่มี comma ต้องไม่ทำให้แพทย์ หอผู้ป่วย ประเภทเคส เลื่อนช่อง"""
    cs = _parse_csv('\n'.join(_csv_case_rows()) + '\n', 'utf-16')
    assert len(cs) == 2
    c = cs[0]
    assert c['procedure'] == 'LC, IOC'
    assert c['diagnosis'] == 'GALLSTONE, CBD STONE'
    assert c['surgeon'] == 'นพ.สมมติ ระบบ'
    assert c['ward'] == 'W5' and c['room'] == 93 and c['is_emergency'] is False
    assert cs[1]['surgeon'] == 'นพ.สมมติ สอง' and cs[1]['is_tf'] is True


def test_csv_month_first_date_not_swapped():
    """ไฟล์ HIS ชุดใหม่เขียน เดือน/วัน/ปี : 11/5/2026 คือ 5 พ.ย. ไม่ใช่ 11 พ.ค."""
    cs = _parse_csv('\n'.join(_csv_case_rows()) + '\n', 'utf-16')
    assert str(cs[0]['sched_date']) == '2026-11-05'


def test_csv_day_first_date_still_works():
    """ไฟล์ชุดเก่า วัน/เดือน/ปี ต้องอ่านได้เหมือนเดิม"""
    rows = _csv_case_rows()
    rows[1] = rows[1].replace('10/28/2026', '28/10/2026').replace('3/25/1970', '25/3/1970').replace('11/5/2026', '5/11/2026')
    rows[2] = rows[2].replace('11/2/2026', '2/11/2026').replace('12/30/1960', '30/12/1960').replace('11/5/2026', '5/11/2026')
    cs = _parse_csv('\n'.join(rows) + '\n', 'utf-16')
    assert str(cs[0]['sched_date']) == '2026-11-05'


def test_csv_utf8_not_misread_as_utf16():
    """ไฟล์ UTF-8 (เช่น บันทึกจาก Excel) ต้องอ่านได้ทั้งความยาวไบต์คู่และคี่"""
    base = '\n'.join(_csv_case_rows()) + '\n'
    for extra in ('', ' '):
        cs = _parse_csv(base + extra, 'utf-8-sig')
        assert len(cs) == 2 and cs[0]['surgeon'] == 'นพ.สมมติ ระบบ'


def test_preop_latest_record_by_real_date():
    """ใบประเมินหลายใบของ HN เดียวกัน : ใบวันล่าสุดจริงต้องชนะ ('9/1/2026' มาก่อน '11/20/2026')"""
    import io
    import preop_merge as PMG
    head = 'hn,weight,height,planicu,blood,estmdate,asa'
    body = ['9000001,60,160,2,2,11/20/2026 00:00:00,2',
            '9000001,60,160,1,1,9/1/2026 00:00:00,4']
    body += [f'90001{i:02d},60,160,2,2,10/{13 + i % 15}/2026 00:00:00,{1 + i % 3}' for i in range(24)]
    up = io.BytesIO(('\n'.join([head] + body) + '\n').encode('utf-8-sig'))
    up.name = 'preop.csv'
    rec = PMG.load_preop(up)['9000001']
    assert rec['ASA'] == '2' and rec['planicu'] == 'ไม่มี' and rec['blood'] == 'ไม่มี'


def test_upload_keeps_hn_hash_through_masking():
    """hn_hash ต้องคิดจาก HN เต็มตอนอ่านไฟล์ และรอดการ mask ของตารางล่วงหน้า/บอร์ดกลาง
    (ไม่งั้นเครื่องที่โหลดเคสจากบอร์ดกลางจะจับคู่กับไฟล์ intraop ไม่ได้)"""
    import json
    import research_log as RL
    import tomorrow_plan as TP
    cs = _parse_csv('\n'.join(_csv_case_rows()) + '\n', 'utf-16')
    assert cs[0]['hn_hash'] == RL.hn_hash('9000001')
    masked = json.loads(json.dumps(TP._mask_cases(cs), ensure_ascii=False, default=str))
    assert masked[0]['hn'] != '9000001' and '9000001' not in json.dumps(masked, ensure_ascii=False)
    assert masked[0]['hn_hash'] == RL.hn_hash('9000001')
    assert 'procnote' not in masked[0]



# ═══════════════ 16. ลดการกด (มุคกี้สั่ง 29 พ.ย. 2026) ═══════════════

_RID = (lambda c: c.get('or_room_assigned') or c.get('room'))


def test_auto_finish_room_closes_forgotten_case_same_room_only():
    """กดเข้าห้องเคสใหม่ ขณะห้องยังมีเคสที่ลืมกดเสร็จ → ระบบกดเสร็จเคสเดิมให้ · ห้องอื่นไม่แตะ"""
    _fresh_state()
    old = _case(id='A', time_entered_or=P._now() - timedelta(minutes=90))
    other = _case(id='B', room=92, or_room_assigned=92, time_entered_or=P._now() - timedelta(minutes=30))
    new = _case(id='C', status='holding_pre', or_room_assigned=None)
    cases = [old, other, new]
    assert P.auto_finish_room(cases, 2, 91, _RID) == 1
    assert old['status'] == 'holding_post' and old.get('auto_finished') is True
    assert old['time_exited_or'] is not None and 85 <= old['actual_duration_min'] <= 95
    assert other['status'] == 'in_or' and 'auto_finished' not in other
    assert new['status'] == 'holding_pre'


def test_auto_finish_room_noop_when_room_free():
    _fresh_state()
    cases = [_case(id='A', status='holding_post'), _case(id='C', status='holding_pre')]
    assert P.auto_finish_room(cases, 1, 91, _RID) == 0
    assert P.auto_finish_room(cases, 1, None, _RID) == 0


def test_auto_discharge_after_3_hours_without_fake_time():
    """เสร็จแล้วค้างเกิน 3 ชม. → จำหน่ายเอง ไม่ใส่เวลาจำหน่าย · ยังไม่ถึง 3 ชม. หรือยังผ่าอยู่ไม่แตะ"""
    _fresh_state()
    now = P._now()
    late = _case(id='A', status='holding_post', time_exited_or=now - timedelta(hours=3, minutes=5))
    rec = _case(id='B', status='recovery', time_exited_or=now - timedelta(hours=4))
    fresh = _case(id='C', status='holding_post', time_exited_or=now - timedelta(hours=2))
    inor = _case(id='D', status='in_or', time_entered_or=now - timedelta(hours=5))
    noexit = _case(id='E', status='holding_post', time_exited_or=None)
    out = P.apply_auto_discharge([late, rec, fresh, inor, noexit], now=now)
    assert {c['id'] for c in out} == {'A', 'B'}
    for c in (late, rec):
        assert c['status'] == 'discharged' and c['time_discharged'] is None and c['auto_discharged'] is True
    assert fresh['status'] == 'holding_post' and inor['status'] == 'in_or' and noexit['status'] == 'holding_post'
    assert P.apply_auto_discharge([late, rec], now=now) == []      # รันซ้ำไม่ทำซ้ำ


# ═══════ 17. ประตูข้อมูลวิจัย : ค่าขอบ วันที่ของแถว TF เข้าห้องช้า ผ่า 2 ครั้ง (1 ธ.ค. 2026) ═══════
# Grok ทัก มุกกี้เคาะ : TF เข้าห้องจริงตั้งแต่ 15:30 ไม่นับ · แถวใช้วันที่ผ่าตัด · เวลารอติดลบ = ค่าว่าง
# ผู้ป่วยผ่า 2 ครั้งในวันเดียว : ข้อมูลซ้ำตัดทิ้ง ผ่าจริงจับคู่ด้วยเวลาและหัตถการ

from datetime import timezone as _TZ
_BKK7 = _TZ(timedelta(hours=7))


def _rc(**k):
    c = dict(id='R1', case_type='Elective', sched_hour=9, sched_min=0, sched_date='2026-11-20')
    c.update(k)
    return c


def test_research_scope_sched_boundary():
    import research_log as RL
    assert RL.in_research_scope(_rc(sched_hour=15, sched_min=29))
    assert not RL.in_research_scope(_rc(sched_hour=15, sched_min=30))
    assert RL.in_research_scope(_rc(sched_hour=None, sched_min=None)), "เวลานัดว่าง = ไม่ตัดออก"


def test_research_scope_tf_cut_by_real_entry():
    import research_log as RL
    tf = dict(is_tf=True, sched_hour=23, sched_min=55)
    assert RL.in_research_scope(_rc(**tf)), "TF ยังไม่เข้าห้อง = ยังอยู่ในขอบเขต"
    assert RL.in_research_scope(_rc(**tf, time_entered_or=datetime(2026, 11, 20, 15, 29, tzinfo=_BKK7)))
    assert not RL.in_research_scope(_rc(**tf, time_entered_or=datetime(2026, 11, 20, 15, 30, tzinfo=_BKK7)))
    assert not RL.in_research_scope(_rc(**tf, time_entered_or='2026-11-21T00:30:00+07:00')), "ข้ามวัน = นอกเวลา"
    assert RL.in_research_scope(_rc(time_entered_or=datetime(2026, 11, 20, 16, 0, tzinfo=_BKK7))), \
        "เคสไม่ใช่ TF ตัดด้วยเวลานัดอย่างเดียว (รับเวร ยังอยู่ในขอบเขต)"


def test_research_mins_negative_is_none():
    import research_log as RL
    a = datetime(2026, 11, 20, 9, 0, tzinfo=_BKK7)
    assert RL._mins(a, a + timedelta(minutes=25)) == 25
    assert RL._mins(a + timedelta(minutes=5), a) is None
    assert RL._mins(None, a) is None


def test_research_sched_iso():
    import research_log as RL
    from datetime import date
    assert RL._sched_iso({'sched_date': date(2026, 11, 20)}) == '2026-11-20'
    assert RL._sched_iso({'sched_date': '2026-11-20'}) == '2026-11-20'
    assert RL._sched_iso({'sched_date': None}) is None and RL._sched_iso({'sched_date': 'xx'}) is None


def test_research_row_date_and_tf_late_purge():
    """แถวใช้วันที่ผ่าตัด (ไม่ใช่วันที่กด) · TF เข้าห้องหลัง 15:30 → แถวที่ seed ไว้และ override_log ถูกลบ
    undo การเข้าห้อง → กลับเข้าขอบเขต เขียนแถวใหม่ · ใช้ฐานชั่วคราวเท่านั้น"""
    import tempfile, sqlite3
    import research_log as RL
    tmp = os.path.join(tempfile.mkdtemp(prefix='orflow_test_'), 't.db')

    def get_connection(*_a, **_k):
        return sqlite3.connect(tmp, timeout=10)
    _old_conn, _old_actor, _old_pg = D.get_conn, D.current_actor, D.IS_POSTGRES
    D.get_conn = get_connection
    D.current_actor = lambda: ('admin', None)
    D.IS_POSTGRES = False
    try:
        tf = _rc(id='TF1', is_tf=True, sched_hour=23, sched_min=55, procedure='LC', surgeon='SURG_012',
                 room=93, ai_predicted_min=90, hn_hash='abc')
        ok = _rc(id='OK1', procedure='LC', surgeon='SURG_012', room=93, ai_predicted_min=90, hn_hash='def')
        assert RL.seed_cases([tf, ok]) == 2
        conn = get_connection()
        assert {tuple(r) for r in conn.execute("SELECT log_date, case_ref FROM research_case_log")} == \
            {('2026-11-20', 'TF1'), ('2026-11-20', 'OK1')}, "seed ไม่ส่งวันที่ = ใช้วันที่ผ่าตัดของเคส"
        conn.close()
        D._ensure_override_log(get_connection())
        conn = get_connection()
        conn.execute("INSERT INTO override_log (logged_at, case_ref, override_min) VALUES ('x','TF1',60)")
        conn.commit(); conn.close()
        # กดเข้าห้องเคสปกติหลังเที่ยงคืน (เวลาเครื่องเป็นวันอื่น) ต้องลงแถวเดิม
        ok['time_entered_or'] = datetime(2026, 11, 20, 9, 30, tzinfo=_BKK7)
        assert RL.log_case_state(ok)
        tf['time_entered_or'] = datetime(2026, 11, 20, 16, 5, tzinfo=_BKK7)
        assert RL.log_case_state(tf) is False
        conn = get_connection()
        rows = {tuple(r) for r in conn.execute("SELECT log_date, case_ref, entered_or_at FROM research_case_log")}
        n_ov = conn.execute("SELECT COUNT(*) FROM override_log WHERE case_ref='TF1'").fetchone()[0]
        conn.close()
        assert {(r[0], r[1]) for r in rows} == {('2026-11-20', 'OK1')}, "TF เข้าห้องหลัง 15:30 ต้องถูกลบ"
        assert n_ov == 0, "override_log ของเคส TF ที่หลุดขอบเขตต้องถูกลบด้วย"
        tf['time_entered_or'] = None                     # ↩️ undo การเข้าห้อง
        assert RL.log_case_state(tf)
    finally:
        D.get_conn, D.current_actor, D.IS_POSTGRES = _old_conn, _old_actor, _old_pg


def test_backfill_pairs_two_surgeries_by_time_and_procedure():
    import backfill_actual as BA
    d = '2026-11-20'
    r_am = ('h', d, 60, None, f'{d} 09:10:00', f'{d} 10:10:00', 'LAPAROSCOPIC CHOLECYSTECTOMY', '93')
    r_pm = ('h', d, 40, None, f'{d} 14:05:00', f'{d} 14:45:00', 'INGUINAL HERNIA REPAIR', '93')
    # แถวข้อมูลวิจัย : (id, actual, src, entered_or_at, sched_time, procedure, room, case_ref)
    L_pm = (2, None, None, None, '13:30', 'Inguinal hernia repair', 93, 'B')
    L_am = (1, None, None, None, '09:00', 'Laparoscopic cholecystectomy', 93, 'A')
    got = {lg[7]: r[2] for r, lg in BA._pair_group([r_am, r_pm], [L_pm, L_am], d)}
    assert got == {'A': 60, 'B': 40}
    # TF ไม่มีเวลา ใช้หัตถการตัดสิน
    L_tf = (3, None, None, None, '23:55', 'Inguinal hernia repair', 93, 'C')
    got = {lg[7]: r[2] for r, lg in BA._pair_group([r_am, r_pm], [L_am, L_tf], d)}
    assert got == {'A': 60, 'C': 40}
    # intraop 2 แถว ข้อมูลวิจัย 1 แถว → เลือกแถวที่ตรงที่สุด อีกแถวไม่ได้คู่
    got = BA._pair_group([r_am, r_pm], [L_pm], d)
    assert len(got) == 1 and got[0][0] is r_pm
    assert BA._pair_group([r_am], [L_am], d) == [(r_am, L_am)]


def test_backfill_late_entry():
    import backfill_actual as BA
    d = '2026-11-20'
    assert not BA._late_entry(f'{d} 15:29:00', d)
    assert BA._late_entry(f'{d} 15:30:00', d)
    assert BA._late_entry('2026-11-21T00:20:00+07:00', d)
    assert not BA._late_entry(None, d)



# ═══════ 18. ไฟล์ intraop รายวัน : วันที่กำกวม ป้ายเลื่อน/ยกเลิก (1 ธ.ค. 2026 ผู้ตรวจโค้ดทัก มุกกี้สั่งแก้) ═══════

def test_resolve_date_order_single_day_file():
    """ไฟล์วันเดียวที่เป็นวันที่ 1-12 : HIS สลับ วัน/เดือน กับ เดือน/วัน ไปมา ต้องอ่านเป็นวันใกล้วันนี้ ไม่ล้ม"""
    import his_csv as HC
    from datetime import date
    ref = date(2026, 12, 5)
    assert HC.resolve_date_order(['12/4/2026 00:00:00'] * 3, ref=ref) == 'MDY'     # 4 ธ.ค. ไม่ใช่ 12 เม.ย.
    assert HC.resolve_date_order(['4/12/2026 00:00:00'] * 3, ref=ref) == 'DMY'
    assert HC.resolve_date_order(['12/12/2026 00:00:00'], ref=ref) in ('DMY', 'MDY')
    assert HC.resolve_date_order(['20/11/2026', '3/11/2026'], ref=ref) == 'DMY', "มีวันเกิน 12 = ใช้ท่าเดิม"
    for bad in (['11/12/2026'], ['13/14/2026']):                 # ใกล้วันนี้ทั้งคู่ / ขัดกันเอง = หยุด ไม่เดา
        try:
            HC.resolve_date_order(bad, ref=date(2026, 11, 28))
            assert False, f"ต้องล้ม : {bad}"
        except ValueError:
            pass


def _intraop_file(rows):
    """ไฟล์ intraop แบบ HIS (UTF-16) ชั่วคราว · rows = [(hn, ห้อง, เวลาเข้า, เวลาออก)] วันที่ 20/11/2026"""
    import tempfile
    head = 'roomdatein,roomtimein,roomdateout,roomtimeout,hn,an,opedate,orroom,icd9cmnm,arrivdate,arrivtime'
    lines = [head] + [f'20/11/2026 00:00:00,{ti},20/11/2026 00:00:00,{to},{hn},1,20/11/2026 00:00:00,{rm},LC,,'
                      for hn, rm, ti, to in rows]
    p = os.path.join(tempfile.mkdtemp(prefix='orflow_test_'), 'intra.csv')
    open(p, 'w', encoding='utf-16').write('\n'.join(lines) + '\n')
    return p


def test_mark_not_in_file_guards_and_outcome_cleared():
    """ติดป้ายเลื่อน/ยกเลิกเฉพาะเคสที่ไม่อยู่ในไฟล์จริง : ไม่ติดเคสที่กดปุ่มแล้ว เคสที่ลงเวลาเพี้ยน
    และห้องที่ไม่อยู่ในไฟล์ · จับคู่เวลาจริงได้ทีหลัง = ล้างป้าย · ใช้ฐานชั่วคราวเท่านั้น"""
    import tempfile, sqlite3, io, contextlib
    import research_log as RL
    import backfill_actual as BA
    tmp = os.path.join(tempfile.mkdtemp(prefix='orflow_test_'), 't.db')

    def get_connection(*_a, **_k):
        return sqlite3.connect(tmp, timeout=10)
    _old_conn, _old_pg = D.get_conn, D.IS_POSTGRES
    D.get_conn = get_connection
    D.IS_POSTGRES = False
    try:
        conn = get_connection()
        RL._ensure_table(conn)
        conn.execute("ALTER TABLE research_case_log ADD COLUMN outcome TEXT")
        conn.execute("ALTER TABLE research_case_log ADD COLUMN outcome_at TEXT")
        d = '2026-11-20'
        for ref, hn, room, ent, oc in (('A', '900000001', 93, None, 'cancel_postpone'),   # ผ่าจริง เคยติดป้ายผิด
                                       ('B', '900000002', 93, None, None),                 # ลงเวลาเพี้ยน (3 นาที)
                                       ('C', '900000003', 93, None, None),                 # ไม่อยู่ในไฟล์ → ติดป้าย
                                       ('D', '900000004', 93, f'{d}T10:00:00+07:00', None),  # กดเข้าห้องแล้ว
                                       ('E', '900000005', 95, None, None)):                # ห้อง 95 ไม่อยู่ในไฟล์
            conn.execute("INSERT INTO research_case_log (log_date, case_ref, hn_hash, room_no, sched_time, "
                         "entered_or_at, outcome) VALUES (?,?,?,?,?,?,?)",
                         (d, ref, RL.hn_hash(hn), room, '09:00', ent, oc))
        conn.commit(); conn.close()
        f = _intraop_file([('900000001', 93, '91000', '101000'), ('900000002', 93, '130000', '130300'),
                           ('900000009', 94, '90000', '100000')])
        with contextlib.redirect_stdout(io.StringIO()):
            res = BA.run(f, apply=True)
            marked = BA.mark_not_in_file(f, apply=True)
        assert res['matched'] == 1
        conn = get_connection()
        oc = dict(conn.execute("SELECT case_ref, outcome FROM research_case_log").fetchall())
        conn.close()
        assert oc == {'A': None, 'B': None, 'C': 'cancel_postpone', 'D': None, 'E': None}, oc
        assert len(marked) == 1
    finally:
        D.get_conn, D.IS_POSTGRES = _old_conn, _old_pg


# ═════════════════════════════ runner ═════════════════════════════

def _run_all():
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith('test_') and callable(f)]
    ok, fails = 0, []
    for name, fn in fns:
        try:
            fn()
            ok += 1
            print(f"  PASS  {name}")
        except AssertionError as ex:
            fails.append((name, f"assert ไม่ผ่าน: {ex}"))
            print(f"  FAIL  {name} : {ex}")
        except Exception as ex:
            fails.append((name, f"{type(ex).__name__}: {ex}"))
            print(f"  ERROR {name} : {type(ex).__name__}: {ex}")
    print("\n" + "=" * 62)
    print(f"ผ่าน {ok}/{len(fns)} รายการ")
    if fails:
        print(f"ไม่ผ่าน {len(fails)} รายการ:")
        for n, why in fails:
            print(f"  - {n}: {why}")
    print("=" * 62)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(_run_all())
