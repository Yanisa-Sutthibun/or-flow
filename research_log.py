# -*- coding: utf-8 -*-
"""
research_log.py — 📊 ตารางวิจัยถาวร `research_case_log` (1 เคสจริง = 1 แถว)
════════════════════════════════════════════════════════════════════════════
มุคกี้อนุมัติดีไซน์ 15 ก.ค. 2026 — เก็บ 3 เรื่องที่ board_state (วนทับ 7 วัน) ไม่เก็บถาวร:
  ① waiting time ห้องรับ-ส่ง (รับเข้า→เข้าห้อง) = ตัวชี้วัดหลักของวิทยานิพนธ์
  ② AI vs actual + ช่วง/ความมั่นใจ ณ ตอนทำนาย — เติม/แก้ actual จากไฟล์ HIS
     ภายหลังได้ด้วย backfill_actual.py (actual_source: 'board' → 'csv')
  ③ ค่าที่พยาบาล ✏️ override

กติกา PDPA/วิจัย:
  · เคส 🎬 สาธิต / 🧪 ทดสอบ (_demo) ไม่เขียนเด็ดขาด
  · surgeon → SURG_xxx (mask ชุดเดียวกับ log อื่น)
  · ผู้ป่วยเก็บเฉพาะ hn_hash = SHA-256(salt+HN) ตัด 16 ตัว — จับคู่ CSV ได้
    แต่ถอดกลับเป็น HN ไม่ได้ · ⚠️ ควรตั้ง `hn_salt = "..."` ใน secrets ทั้ง
    เครื่อง รพ. และ cloud (ใช้ค่าเดียวกัน ไม่งั้น hash ไม่ตรงกัน จับคู่ไม่เจอ)

วิธีใช้: เรียก log_case_state(case) หลังทุกปุ่มบนบอร์ด (รับเข้า/เข้าห้อง/เสร็จ/
จำหน่าย/↩️ undo) — upsert ตาม (log_date, case_ref) เรียกซ้ำกี่ครั้งก็ได้
undo ก็แค่เขียนสถานะล่าสุดทับ (เวลาที่ถูกล้างจะกลายเป็น NULL ตามจริง)
fail-safe ทุกชั้น: DB พัง → คืน False เงียบ ๆ บอร์ดทำงานต่อปกติ
"""
from __future__ import annotations

import hashlib
import os


# ─────────────────────────── helpers ───────────────────────────

def rehearsal_on() -> bool:
    """🎭 15 พ.ย. 2026 (มุกกี้สั่ง): โหมดซ้อมบันทึก ให้เคสสาธิตผ่านประตูวิจัยได้
    เพื่อซ้อมเส้นทางบันทึกทั้งสาย (research_case_log / override_log / shadow_v2_log)
    ระหว่าง try out · ที่มา: บั๊กนาฬิกาทำให้ research_case_log ว่างมา 4 เดือนโดยไม่มีใครรู้
    เพราะเคสสาธิตถูกกันออกเสมอ จึงไม่เคยมีการซ้อมที่ไปถึงตาราง
    เปิดได้เมื่อครบ 3 เงื่อนไขใน secrets เท่านั้น (ขาดข้อใด = ปิด):
      instance_mode = "demo"  ·  db_schema = "demo"  ·  research_log_rehearsal = true
    ระบบจริง (schema orsurg) ไม่มีทางเข้าเงื่อนไขนี้ ประตูทำงานเหมือนเดิมทุกอย่าง
    ⚠️ ข้อมูลที่ได้เป็นการตรวจระบบ ไม่ใช่ข้อมูลวิจัย ห้ามนำไปรายงานในเล่ม"""
    try:
        import streamlit as _st
        _g = lambda k: str(_st.secrets.get(k, '')).strip().lower()
        return (_g('instance_mode') == 'demo' and _g('db_schema') == 'demo'
                and _g('research_log_rehearsal') in ('1', 'true', 'yes', 'on'))
    except Exception:
        return False


def in_research_scope(case) -> bool:
    """🚪 ประตูข้อมูลวิจัย — เกณฑ์คัดเข้าบังคับด้วยซอฟต์แวร์:
    ① ไม่ใช่เคสสาธิต/ทดสอบ (_demo) ② เป็น elective เท่านั้น
    ③ ไม่ใช่เคสนอกเวลา (นัดจริง ≥ 15:30 หรือระบุ "นอกเวลา") — เพิ่ม 2 ส.ค. 2026
      ตามขอบเขตวิทยานิพนธ์: elective ในเวลาราชการ ตัดที่เวลานัด 15:30
      (เคส "รับเวร" = เริ่มในเวลาแต่จบช้า ยังอยู่ในขอบเขต · TF ตัดด้วยเวลานัดไม่ได้
      เพราะ 23:55 เป็นแค่ placeholder เรียงท้ายคิว)
    ④ 🕒 1 ธ.ค. 2026 (มุกกี้เคาะ): เคส TF ที่เข้าห้องจริงตั้งแต่ 15:30 (หรือข้ามวัน) = นอกขอบเขต
      ยังขึ้นบอร์ดได้ตามปกติ · แถวที่สร้างไว้ตอนอัปโหลดถูกลบโดย log_case_state
    เคสนอกขอบเขตทุกชนิดใช้บอร์ด/AI ได้ครบ แต่ไม่ทิ้งรอยใน log วิจัยใด ๆ
    (research_case_log / override_log / shadow_v2_log ใช้ประตูนี้ร่วมกัน)"""
    if case is None:
        return False
    if case.get('_demo') and not rehearsal_on():   # 🎭 เคสสาธิตผ่านได้เฉพาะโหมดซ้อมของแอป DEMO
        return False
    if case.get('is_emergency'):
        return False
    # ➕ 26 พ.ย. 2026 (มุกกี้เคาะ): เคสที่เพิ่มด้วยมือ (id ขึ้นต้น MANUAL_) ไม่เก็บในข้อมูลวิจัย
    #    ข้อมูลวิจัยใช้เฉพาะเคสจากตารางผ่าตัด HIS · เคสเพิ่มมือไม่มี HN ให้จับคู่ intraop
    if str(case.get('id') or '').startswith('MANUAL_'):
        return False
    ct = str(case.get('case_type') or 'Elective').strip().lower()
    if ct != 'elective':
        return False
    # ③ นอกเวลา — เกณฑ์เดียวกับ case_shift_class (ทำซ้ำในนี้ กัน circular import)
    if case.get('is_after_note'):
        return False
    if not case.get('is_tf'):
        try:
            _sm = int(case.get('sched_hour')) * 60 + int(case.get('sched_min') or 0)
            if _sm >= 15 * 60 + 30:
                return False
        except (TypeError, ValueError):
            pass
    elif _tf_entered_late(case):
        return False
    return True


def _sched_iso(case) -> str | None:
    """วันที่ผ่าตัดของเคส (sched_date) เป็น 'YYYY-MM-DD' · รับ date หรือข้อความ (บอร์ดที่ restore) · ไม่รู้คืน None"""
    d = case.get('sched_date') if case else None
    if d is None:
        return None
    s = d.isoformat()[:10] if hasattr(d, 'isoformat') else str(d).strip()[:10]
    import re as _re
    return s if _re.fullmatch(r'\d{4}-\d{2}-\d{2}', s) else None


def _tf_entered_late(case) -> bool:
    """🕒 1 ธ.ค. 2026 (มุกกี้เคาะ): เคส TF ที่เข้าห้องจริงตั้งแต่ 15:30 หรือหลังเที่ยงคืน (วันถัดจากวันผ่าตัด)
    ยังไม่เข้าห้อง = ยังไม่รู้ → False (ยังอยู่ในขอบเขต)"""
    if not case or not case.get('is_tf'):
        return False
    ent = _to_dt(case.get('time_entered_or'))
    if not ent or not hasattr(ent, 'hour'):
        return False
    sd = _sched_iso(case)
    if sd and ent.date().isoformat() > sd:
        return True
    return ent.hour * 60 + ent.minute >= 15 * 60 + 30


def _purge_case(case) -> None:
    """🧹 1 ธ.ค. 2026: เคสที่หลุดขอบเขตหลังเข้าห้อง (TF เข้าห้องหลัง 15:30) ต้องไม่ทิ้งรอยในข้อมูลวิจัย
    ลบแถว research_case_log (ที่สร้างไว้ตอนอัปโหลด) และ override_log ของเคสนี้ · case_ref ผูกวันที่อยู่แล้ว
    fail-safe : พังไม่กระทบบอร์ด"""
    cref = str(case.get('id') or '')
    if not cref:
        return
    try:
        from main_or_db import get_conn, _table_columns
        conn = get_conn()
        try:
            _ensure_table(conn)
            conn.execute("DELETE FROM research_case_log WHERE case_ref=?", (cref,))
            if _table_columns(conn, 'override_log'):     # มีตารางก่อนค่อยลบ (Postgres ล้มแล้วทั้งธุรกรรมพัง)
                conn.execute("DELETE FROM override_log WHERE case_ref=?", (cref,))
            conn.commit()
        finally:
            conn.close()
    except Exception as ex:
        print(f"[research_log] ลบแถวเคสนอกขอบเขตไม่สำเร็จ (ข้าม): {ex}")


def _salt() -> str:
    """salt สำหรับ hash HN — ลำดับ: secrets → env → default (ควรตั้งใน secrets!)"""
    try:
        import streamlit as st
        s = st.secrets.get('hn_salt')
        if s:
            return str(s)
    except Exception:
        pass
    return os.environ.get('OR_HN_SALT') or 'orflow-default-salt'


def hn_hash(hn) -> str | None:
    """SHA-256(salt+HN) ตัด 16 hex — ใช้ร่วมกับ backfill_actual.py"""
    hn = str(hn or '').strip()
    if not hn:
        return None
    return hashlib.sha256((_salt() + hn).encode('utf-8')).hexdigest()[:16]


def _to_dt(t):
    """รับได้ทั้ง datetime และ ISO string (เคสที่ถูก restore จากบอร์ดกลาง)"""
    if t is None or not isinstance(t, str):
        return t
    from datetime import datetime
    try:
        return datetime.fromisoformat(t)
    except ValueError:
        return None


def _iso(t) -> str | None:
    t = _to_dt(t)
    try:
        return t.isoformat(timespec='seconds') if t else None
    except Exception:
        return None


def _mins(a, b) -> int | None:
    """นาทีจาก a→b (คืน None ถ้าข้อมูลไม่ครบ)
    🐛 1 ธ.ค. 2026 (Grok ทัก มุกกี้เคาะ): ติดลบ = ลงเวลาผิด คืน None ไม่ปัดเป็น 0 (กันค่าเฉลี่ยเวลารอต่ำกว่าจริง)"""
    a, b = _to_dt(a), _to_dt(b)
    if not a or not b:
        return None
    try:
        m = (b - a).total_seconds() / 60
    except TypeError:
        return None
    return int(m) if m >= 0 else None


def _int(v):
    try:
        return int(round(float(v))) if v is not None else None
    except (TypeError, ValueError):
        return None


# ─────────────────────────── table ───────────────────────────

def _ensure_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS research_case_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date TEXT NOT NULL,
            case_ref TEXT NOT NULL,
            hn_hash TEXT,
            room_no INTEGER,
            division TEXT,
            procedure_name TEXT,
            surgeon_code TEXT,
            age INTEGER,
            ward TEXT,
            sched_time TEXT,
            arrived_holding_at TEXT,
            entered_or_at TEXT,
            exited_or_at TEXT,
            exit_to TEXT,
            discharged_at TEXT,
            wait_holding_min INTEGER,
            wait_post_min INTEGER,
            pred_ai_min INTEGER,
            pred_lo INTEGER,
            pred_hi INTEGER,
            pred_confidence TEXT,
            pred_proc_n INTEGER,
            user_override_min INTEGER,
            actual_or_min INTEGER,
            actual_source TEXT,
            csv_updated_at TEXT,
            updated_at TEXT,
            actor_role TEXT,
            actor_room INTEGER
        )""")
    conn.commit()
    # 🔁 migration (11 ส.ค. 2026 · ตรวจระบบข้อ 3): ตารางเดิมยังไม่มีคอลัมน์ actor
    #    เก็บแค่ "บทบาท + เลขจอห้อง" ไม่ใช่ข้อมูลส่วนบุคคล (ดู main_or_db.current_actor)
    try:
        from main_or_db import _table_columns
        _cols = _table_columns(conn, 'research_case_log')
        if 'actor_role' not in _cols:
            conn.execute("ALTER TABLE research_case_log ADD COLUMN actor_role TEXT")
        if 'actor_room' not in _cols:
            conn.execute("ALTER TABLE research_case_log ADD COLUMN actor_room INTEGER")
        # 🔔 ระบบเรียกคิว (13 ส.ค. 2026): เวลาเรียกจริง + เวลาแผน + จอที่กด —
        #    ตอบตัวชี้วัด "เรียกแล้วผู้ป่วยรอไม่เกิน 60 นาที" ได้ตรง ๆ
        #    (called_at → arrived_holding_at → entered_or_at อยู่แถวเดียวกัน)
        # 🕒 15 พ.ย. 2026 (มุกกี้สั่ง): entered_or_pressed_at = เวลาที่กดปุ่มเข้าห้องจริง
        #    มีค่าเฉพาะเคสที่ถูกแก้เวลาเข้าห้องภายหลัง (entered_or_at = เวลาที่แก้แล้ว)
        #    ว่าง = ไม่เคยแก้ entered_or_at คือเวลากดปุ่มตามเดิม
        for _ck, _ct in (('called_at', 'TEXT'), ('call_planned_hhmm', 'TEXT'),
                         ('call_source', 'TEXT'), ('entered_or_pressed_at', 'TEXT'),
                         ('pred_source', 'TEXT')):   # 🧭 ชั้นที่ให้คำทำนาย (15 พ.ย. 2026)
            if _ck not in _cols:
                conn.execute(f"ALTER TABLE research_case_log ADD COLUMN {_ck} {_ct}")
        conn.commit()
    except Exception as _mx:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[research_log] เพิ่มคอลัมน์ actor ไม่สำเร็จ (ใช้ต่อได้): {_mx}")
    # 🔒 เปิด RLS ทันทีที่ตารางเกิด (26 ก.ค. 2026) — กันประตู REST API ของ
    #    Supabase โดยไม่ต้องจำไปรัน SQL มือ · sqlite ไม่รู้จักคำสั่งนี้ = ข้ามเงียบ
    try:
        conn.execute("ALTER TABLE research_case_log ENABLE ROW LEVEL SECURITY")
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


def log_case_state(case) -> bool:
    """upsert สถานะปัจจุบันของเคสลง research_case_log — เรียกหลังทุกปุ่มบนบอร์ด"""
    try:
        if not in_research_scope(case):    # 🚪 สาธิต/ทดสอบ/ฉุกเฉิน — ไม่เข้าข้อมูลวิจัย
            if _tf_entered_late(case):     # 🕒 TF เข้าห้องหลัง 15:30 : ลบแถวที่สร้างไว้ตอนอัปโหลด
                _purge_case(case)
            return False
        cref = str(case.get('id') or '')
        if not cref:
            return False

        from main_or_db import (get_conn, _mask_staff_for_log, _now,
                                current_actor)
        # 🐛 15 พ.ย. 2026 (เจอระหว่างทดสอบ แจ้งมุกกี้แล้ว): main_or_db._now() คืน "ข้อความ"
        #    ไม่ใช่ datetime → now.date() ล้มทุกครั้ง ถูก except ด้านล่างกลืน คืน False เงียบ ๆ
        #    = research_case_log ไม่เคยถูกเขียนจากปุ่มบนบอร์ดเลยตั้งแต่ 18 ก.ค. 2026
        #    แก้: ใช้ datetime เวลาไทยตรงนี้เอง (รูปแบบเดียวกับ time_* ของเคสบนบอร์ด)
        from datetime import datetime as _dtm, timezone as _tzc, timedelta as _tdl
        now = _dtm.now(_tzc(_tdl(hours=7)))
        # 📅 1 ธ.ค. 2026 (Grok ทัก มุกกี้เคาะ): ใช้วันที่ผ่าตัดของเคส ไม่ใช่วันที่กดปุ่ม
        #    เดิมกดหลังเที่ยงคืน = ได้แถวใหม่ของวันถัดไป แยกจากแถวเดิมของเคสเดียวกัน
        log_date = _sched_iso(case) or now.date().isoformat()

        # ── เตรียมค่าจาก case dict (ความจริงล่าสุด รวมผล undo แล้ว) ──
        arrived = case.get('time_arrived_holding')
        entered = case.get('time_entered_or')
        exited = case.get('time_exited_or')
        disch = case.get('time_discharged')
        status = case.get('status')
        exit_to_new = ('recovery' if status == 'recovery'
                       else 'holding' if status == 'holding_post' else None)
        try:
            room = int(float(case.get('or_room_assigned')
                             or case.get('room') or 0)) or None
        except (TypeError, ValueError):
            room = None
        _sh, _sm = case.get('sched_hour'), case.get('sched_min')
        sched = (f"{int(_sh):02d}:{int(_sm or 0):02d}"
                 if _sh is not None else None)
        rng = case.get('predicted_range') or (None, None)
        try:
            lo, hi = _int(rng[0]), _int(rng[1])
        except (TypeError, IndexError):
            lo, hi = None, None
        actual_new = _int(case.get('actual_duration_min'))
        # 👣 จอไหนเป็นคนกดปุ่มล่าสุดของเคสนี้ (upsert = ทับด้วยคนกดล่าสุดเสมอ)
        actor_role, actor_room = current_actor()

        vals = {
            # 🔑 22 พ.ย. 2026: ใช้ hash ที่คิดไว้ตอนอ่านไฟล์ (HN เต็ม) ก่อน · HN ที่ถูกตัดเหลือ 4 ตัวท้าย ('…1234')
            #    เอามาคิด hash ไม่ได้ (จะไม่ตรงกับไฟล์ intraop) จึงปล่อยว่างแทนค่าที่ผิด
            'hn_hash': case.get('hn_hash') or (
                None if str(case.get('hn') or '').strip().startswith('…') else hn_hash(case.get('hn'))),
            'room_no': room,
            'division': str(case.get('division') or ''),
            'procedure_name': str(case.get('procedure') or ''),
            'surgeon_code': _mask_staff_for_log(case.get('surgeon')),
            'age': _int(case.get('age')),
            'ward': str(case.get('ward') or ''),
            'sched_time': sched,
            'arrived_holding_at': _iso(arrived),
            'entered_or_at': _iso(entered),
            'entered_or_pressed_at': _iso(case.get('time_entered_or_pressed')),
            'exited_or_at': _iso(exited),
            'discharged_at': _iso(disch),
            'wait_holding_min': _mins(arrived, entered),
            'wait_post_min': _mins(exited, disch),
            'pred_ai_min': _int(case.get('ai_predicted_min')
                                or case.get('predicted_min')),
            'pred_lo': lo, 'pred_hi': hi,
            'pred_confidence': case.get('confidence'),
            'pred_proc_n': _int(case.get('proc_n')),
            'pred_source': case.get('pred_source'),   # 🧭 thesis_ML_v4@<วันที่ export> / thesis_ML / local_history / default
            'user_override_min': _int(case.get('user_override_min')),
            # 🔔 ระบบเรียกคิว: เวลาเรียกจริง (📣/🔔) + เวลาแผนที่แช่แข็งตอนกด
            #    + จอที่กด — undo การเรียกแล้ว upsert รอบถัดไปจะกลายเป็น NULL ตามจริง
            'called_at': _iso(case.get('call_time')),
            'call_planned_hhmm': case.get('call_planned_hhmm'),
            'call_source': case.get('call_from'),
            'updated_at': now.isoformat(timespec='seconds'),
            'actor_role': actor_role,
            'actor_room': actor_room,
        }

        conn = get_conn()
        try:
            _ensure_table(conn)
            # 🛟 15 พ.ย. 2026: ถ้าเติมคอลัมน์ใหม่ไม่สำเร็จ (สิทธิ์ ALTER บน cloud) อย่าให้
            #    log วิจัยของทุกเคสล้มตาม → ตัดคอลัมน์นั้นออกจากรอบนี้แล้วเขียนส่วนที่เหลือ
            try:
                from main_or_db import _table_columns as _tcols
                _have_cols = _tcols(conn, 'research_case_log')
                for _nk in ('entered_or_pressed_at', 'pred_source'):
                    if _nk not in _have_cols:
                        vals.pop(_nk, None)
                        print(f"[research_log] ไม่มีคอลัมน์ {_nk} : ข้ามคอลัมน์นี้")
            except Exception:
                vals.pop('entered_or_pressed_at', None)
                vals.pop('pred_source', None)
            row = conn.execute(
                "SELECT id, exit_to, actual_or_min, actual_source "
                "FROM research_case_log WHERE log_date=? AND case_ref=?",
                (log_date, cref)).fetchone()

            # exit_to: จำครั้งแรกที่รู้ไว้ (ตอน discharged สถานะไม่บอกแล้วว่าออกไปทางไหน)
            # actual: ค่าจาก CSV (ทางการ) ห้ามโดนปุ่มบอร์ดทับ/ล้าง
            if row is not None:
                _id, exit_old, act_old, src_old = row[0], row[1], row[2], row[3]
                vals['exit_to'] = exit_to_new or exit_old
                if src_old == 'csv':
                    vals['actual_or_min'] = act_old
                    vals['actual_source'] = 'csv'
                else:
                    vals['actual_or_min'] = actual_new
                    vals['actual_source'] = 'board' if actual_new is not None else None
                if vals.get('hn_hash') is None:
                    vals.pop('hn_hash', None)      # ไม่รู้ hash รอบนี้ = คงค่าที่เคยบันทึกไว้ ไม่ทับด้วยค่าว่าง
                sets = ', '.join(f"{k}=?" for k in vals)
                conn.execute(
                    f"UPDATE research_case_log SET {sets} WHERE id=?",
                    (*vals.values(), _id))
            else:
                vals['exit_to'] = exit_to_new
                vals['actual_or_min'] = actual_new
                vals['actual_source'] = 'board' if actual_new is not None else None
                cols = ['log_date', 'case_ref'] + list(vals.keys())
                qs = ','.join('?' * len(cols))
                conn.execute(
                    f"INSERT INTO research_case_log ({', '.join(cols)}) "
                    f"VALUES ({qs})", (log_date, cref, *vals.values()))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as ex:
        print(f"[research_log] ข้ามเคสนี้ (ไม่กระทบบอร์ด): {ex}")
        return False


# ─────────────────────── สร้างแถวตั้งแต่ตอนอัปโหลด ───────────────────────

def seed_cases(cases, log_date=None) -> int:
    """🌱 23 พ.ย. 2026 (มุกกี้สั่ง: "ถ้า upload ก็เริ่มบันทึกได้เลย แล้วเคสไหนไม่มีก็บันทึกข้อมูลย้อนหลังจาก intraop")
    สร้างแถว research_case_log ให้ทุกเคสที่เข้าเกณฑ์วิจัยทันทีที่ตารางขึ้นบอร์ด พร้อมค่าที่ AI ทำนาย
    เหตุผล : เดิมแถวเกิดเมื่อมีคนกดปุ่มเท่านั้น เคสที่ไม่มีใครกดเลยจึงไม่มีแถวให้ backfill_actual.py
    เติมเวลาจริงจากไฟล์ intraop

    · สร้างเฉพาะเคสที่ยังไม่มีแถวของวันนั้น (log_date + case_ref) ไม่แตะแถวที่มีอยู่ : เรียกซ้ำได้
    · ปุ่มบนบอร์ดยัง upsert ลงแถวเดียวกันผ่าน log_case_state ตามเดิม
    · ผ่านประตู in_research_scope เหมือนทุกตารางวิจัย · ใช้ connection เดียวทั้งชุด
    · log_date ไม่ส่ง = วันที่ผ่าตัดของแต่ละเคส (ไม่รู้ = วันนี้ เวลาไทย) · ส่งเมื่อสร้างย้อนหลังจากบอร์ดที่เก็บไว้
      (📅 1 ธ.ค. 2026 ให้ตรงกับ log_case_state)
    คืนจำนวนแถวที่สร้าง · fail-safe : พังคืน 0 ไม่กระทบบอร์ด"""
    try:
        todo = [c for c in (cases or []) if in_research_scope(c) and str(c.get('id') or '')]
        if not todo:
            return 0
        import re as _re
        from main_or_db import get_conn, _mask_staff_for_log, current_actor
        from datetime import datetime as _dtm, timezone as _tzc, timedelta as _tdl
        now = _dtm.now(_tzc(_tdl(hours=7)))
        _today = now.date().isoformat()
        _fixed = str(log_date)[:10] if log_date else None

        def _ld(c):
            return _fixed or _sched_iso(c) or _today
        try:
            actor_role, actor_room = current_actor()
        except Exception:
            actor_role, actor_room = None, None

        def _surg(v):
            s = str(v or '').strip()
            return s if _re.fullmatch(r'SURG_\d+', s) else _mask_staff_for_log(s)   # รหัสอยู่แล้ว ไม่แปลงซ้ำ

        conn = get_conn()
        n = 0
        try:
            _ensure_table(conn)
            have = set()
            for _d in sorted({_ld(c) for c in todo}):
                have |= {(_d, str(r[0])) for r in conn.execute(
                    "SELECT case_ref FROM research_case_log WHERE log_date=?", (_d,)).fetchall()}
            try:
                from main_or_db import _table_columns as _tcols
                _cols = _tcols(conn, 'research_case_log')
            except Exception:
                _cols = None
            for case in todo:
                cref = str(case.get('id'))
                log_date = _ld(case)
                if (log_date, cref) in have:
                    continue
                try:
                    room = int(float(case.get('or_room_assigned') or case.get('room') or 0)) or None
                except (TypeError, ValueError):
                    room = None
                _sh, _sm = case.get('sched_hour'), case.get('sched_min')
                rng = case.get('predicted_range') or (None, None)
                try:
                    lo, hi = _int(rng[0]), _int(rng[1])
                except (TypeError, IndexError):
                    lo, hi = None, None
                vals = {
                    'log_date': log_date, 'case_ref': cref,
                    'hn_hash': case.get('hn_hash') or (
                        None if str(case.get('hn') or '').strip().startswith('…') else hn_hash(case.get('hn'))),
                    'room_no': room,
                    'division': str(case.get('division') or ''),
                    'procedure_name': str(case.get('procedure') or ''),
                    'surgeon_code': _surg(case.get('surgeon')),
                    'age': _int(case.get('age')),
                    'ward': str(case.get('ward') or ''),
                    'sched_time': (f"{int(_sh):02d}:{int(_sm or 0):02d}" if _sh is not None else None),
                    'pred_ai_min': _int(case.get('ai_predicted_min') or case.get('predicted_min')),
                    'pred_lo': lo, 'pred_hi': hi,
                    'pred_confidence': case.get('confidence'),
                    'pred_proc_n': _int(case.get('proc_n')),
                    'pred_source': case.get('pred_source'),
                    'updated_at': now.isoformat(timespec='seconds'),
                    'actor_role': actor_role, 'actor_room': actor_room,
                }
                if _cols is not None:
                    vals = {k: v for k, v in vals.items() if k in _cols}
                else:
                    vals.pop('pred_source', None)
                cols = list(vals)
                conn.execute(
                    f"INSERT INTO research_case_log ({', '.join(cols)}) "
                    f"VALUES ({','.join('?' * len(cols))})", tuple(vals.values()))
                have.add((log_date, cref))
                n += 1
            conn.commit()
        finally:
            conn.close()
        return n
    except Exception as ex:
        print(f"[research_log] seed_cases ไม่สำเร็จ (ข้าม): {ex}")
        return 0
