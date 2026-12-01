# -*- coding: utf-8 -*-
"""
backfill_actual.py — 📥 เติม/แก้เวลาผ่าตัดจริงใน research_case_log จากไฟล์ HIS
════════════════════════════════════════════════════════════════════════════
ใช้เมื่อ: อยากทับค่า actual จากปุ่มบอร์ด ('board') ด้วยค่าทางการจากไฟล์
intraop/รายงาน HIS ('csv' — ถือว่าแม่นกว่า และจะไม่ถูกปุ่มบอร์ดทับกลับ)

รูปแบบไฟล์ที่รับ
  (ก) ไฟล์ intraop ที่ export จาก HIS ตรง ๆ (.csv / .xls / .xlsx) : ใช้ได้เลย ไม่ต้องแก้ไฟล์
      ระบบต่อแถวที่ขึ้นบรรทัดใหม่ผิดให้เอง (22 พ.ย. 2026)
  (ข) ไฟล์ทั่วไป (.csv / .xlsx): ต้องมีคอลัมน์ (ชื่อยืดหยุ่น เดาให้อัตโนมัติ)
  · hn                     — HN ผู้ป่วย (ใช้ hash จับคู่ ไม่เก็บลง DB)
  · date / op_date         — วันที่ผ่าตัด (YYYY-MM-DD หรือ พ.ศ. ก็แปลงให้)
  · duration / นาที        — เวลาใช้ห้องจริง (นาที)  ← มีอันนี้ใช้อันนี้เลย
    หรือ in_time + out_time — เวลาเข้า/ออกห้อง (HH:MM) ให้คำนวณนาทีให้

วิธีใช้ (จากเครื่องที่มี secrets — เครื่อง รพ.):
    python backfill_actual.py ไฟล์.csv            # DRY-RUN: โชว์ว่าจะจับคู่/แก้อะไร
    python backfill_actual.py ไฟล์.csv --apply    # เขียนจริง

⚠️ salt: ต้องรันบนเครื่องที่ตั้ง hn_salt ตัวเดียวกับแอป (secrets/ENV)
ไม่งั้น hash ไม่ตรง จับคู่ไม่เจอ
"""
from __future__ import annotations

import sys

from research_log import hn_hash


def _read_his_intraop(path: str, present: list | None = None):
    """📄 22 พ.ย. 2026 (มุกกี้สั่ง: "แก้ไข script ให้ upload csv ได้ แล้วก็เขียน code แก้พวกเว้นบรรทัดผิดด้วย")
    ไฟล์ intraop ที่ export จาก HIS ตรง ๆ (.csv UTF-16 หรือ .xls/.xlsx) → [(hn_hash, วันที่ ISO, นาที)]
    อ่านผ่าน his_csv ตัวเดียวกับตัวนำเข้าสถิติ : ต่อแถวที่ขึ้นบรรทัดใหม่กลางช่องกลับเป็นแถวเดียว
    ตรวจลำดับวันที่ (วัน/เดือน หรือ เดือน/วัน) จากทั้งคอลัมน์ · แถวที่ต่อกลับไม่ลงจะถูกข้ามและรายงานจำนวน
    คืน None ถ้าไฟล์ไม่ใช่รูปแบบ intraop ของ HIS (ให้ตัวอ่านแบบทั่วไปลองต่อ)
    present (list) : 🚫 1 ธ.ค. 2026 เติม (hn_hash, วันที่, ห้อง) ของทุกแถวที่มีเวลาเข้าหรือออกห้อง
      แม้เวลารวมผิดปกติ (ผ่าจริงแต่ลงเวลาเพี้ยน) ให้ mark_not_in_file ไม่ติดป้ายเลื่อน/ยกเลิกผิด
    ⛔ ไม่พิมพ์เนื้อหาแถว (มี HN และชื่อผู้ป่วย)"""
    import his_csv as HC
    import update_stats_from_his as U
    from datetime import datetime as _dtm
    try:
        hdr, rows, info = U._read_intraop(path)
    except Exception:
        return None
    I = {k: HC.col(hdr, k) for k in ('hn', 'opedate', 'roomdatein', 'roomtimein',
                                     'roomdateout', 'roomtimeout', 'arrivdate', 'arrivtime',
                                     'icd9cmnm', 'orroom')}   # 👥 1 ธ.ค. 2026: หัตถการ ห้อง ไว้จับคู่ผ่า 2 ครั้งในวันเดียว
    if min(I['hn'], I['opedate'], I['roomtimein'], I['roomtimeout']) < 0:
        return None
    order = U._date_order(r[I['opedate']] for r in rows if len(r) > I['opedate'])

    def g(r, ix):
        return r[ix].strip() if 0 <= ix < len(r) else ''

    out, n_notime = [], 0
    for r in rows:
        hn, d = g(r, I['hn']), HC.to_iso(g(r, I['opedate']), order)
        if not hn or not d:
            continue
        in_ts = U._ts(HC.to_iso(g(r, I['roomdatein']), order) or d, g(r, I['roomtimein']))
        out_ts = U._ts(HC.to_iso(g(r, I['roomdateout']), order) or d, g(r, I['roomtimeout']))
        if present is not None and (in_ts or out_ts):
            present.append((hn_hash(hn), d, g(r, I['orroom'])))
        if not in_ts or not out_ts:
            n_notime += 1                     # ไม่มีเวลาเข้าหรือออกห้อง = ไม่ได้ผ่าจริง (เลื่อน ยกเลิก)
            continue
        dur = int((_dtm.fromisoformat(out_ts) - _dtm.fromisoformat(in_ts)).total_seconds() // 60)
        if dur < 0:
            dur += 24 * 60                    # ข้ามเที่ยงคืนแต่ HIS ลงวันออกเป็นวันเดิม
        if 5 <= dur <= 1440:
            # 🕒 23 พ.ย. 2026: เก็บเวลามาถึง เข้าห้อง ออกห้อง ไว้เติมให้เคสที่ไม่มีใครกดปุ่มบนบอร์ด
            arr_ts = U._ts(HC.to_iso(g(r, I['arrivdate']), order) or d, g(r, I['arrivtime']))
            if dur and out_ts < in_ts:        # ข้ามเที่ยงคืนแต่ HIS ลงวันออกเป็นวันเดิม
                out_ts = (_dtm.fromisoformat(in_ts) + __import__('datetime').timedelta(minutes=dur)
                          ).strftime('%Y-%m-%d %H:%M:%S')
            out.append((hn_hash(hn), d, dur, arr_ts, in_ts, out_ts,
                        g(r, I['icd9cmnm']), g(r, I['orroom'])))
    print(f"ไฟล์ intraop ของ HIS : {len(rows)} แถว · ต่อแถวที่แตกบรรทัดกลับ {info.get('rejoined', 0)} เคส · "
          f"แถวเสียที่ต่อไม่ลง {info.get('bad', 0)} · ไม่มีเวลาเข้าออกห้อง {n_notime}")
    return out


def _read_rows(path: str, present: list | None = None):
    import pandas as pd
    his = _read_his_intraop(path, present)
    if his is not None:
        return his
    if path.lower().endswith(('.xlsx', '.xls')):
        df = pd.read_excel(path, dtype=str)
    else:
        # ไฟล์ทั่วไป : ลอง UTF-8 ก่อน ไม่ได้ค่อย UTF-16 (ไฟล์จาก HIS)
        try:
            df = pd.read_csv(path, dtype=str, encoding='utf-8-sig')
        except UnicodeError:
            df = pd.read_csv(path, dtype=str, encoding='utf-16')
    df.columns = [str(c).strip().lower() for c in df.columns]

    def _pick(*names):
        for n in names:
            if n in df.columns:
                return n
        return None

    c_hn = _pick('hn', 'เลข hn', 'hn.')
    c_date = _pick('op_date', 'date', 'วันที่', 'opdate')
    c_dur = _pick('duration', 'duration_min', 'นาที', 'room_use', 'เวลาใช้ห้อง')
    c_in = _pick('in_time', 'time_in', 'เข้าห้อง', 'in_or')
    c_out = _pick('out_time', 'time_out', 'ออกห้อง', 'out_or')
    if not c_hn or not c_date or not (c_dur or (c_in and c_out)):
        raise SystemExit(f"❌ หาคอลัมน์ไม่ครบ (เจอ: {list(df.columns)}) — "
                         f"ต้องมี hn + date + (duration หรือ in_time/out_time)")

    rows = []
    for _, r in df.iterrows():
        hn = str(r.get(c_hn) or '').strip()
        d = str(r.get(c_date) or '').strip()[:10].replace('/', '-')
        # พ.ศ. → ค.ศ. (2569-07-15 → 2026-07-15)
        try:
            y = int(d.split('-')[0])
            if y > 2400:
                d = f"{y - 543}{d[4:]}"
        except (ValueError, IndexError):
            continue
        dur = None
        if c_dur and r.get(c_dur):
            try:
                dur = int(round(float(r[c_dur])))
            except (TypeError, ValueError):
                dur = None
        if dur is None and c_in and c_out and r.get(c_in) and r.get(c_out):
            try:
                h1, m1 = str(r[c_in]).strip().split(':')[:2]
                h2, m2 = str(r[c_out]).strip().split(':')[:2]
                dur = (int(h2) * 60 + int(m2)) - (int(h1) * 60 + int(m1))
                if dur < 0:
                    dur += 24 * 60          # ข้ามเที่ยงคืน
            except (ValueError, IndexError):
                dur = None
        if hn and d and dur and dur > 0:
            rows.append((hn_hash(hn), d, dur, None, None, None, '', ''))   # ไฟล์ทั่วไป : ไม่มีเวลารายจุด
    if present is not None:
        present.extend((r[0], r[1], '') for r in rows)
    return rows


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    run(sys.argv[1], '--apply' in sys.argv)


def _naive(t):
    """เวลา ISO (มีหรือไม่มี +07:00) หรือ 'YYYY-MM-DD HH:MM:SS' → datetime ไม่มี tz · อ่านไม่ได้คืน None"""
    from datetime import datetime as _d
    try:
        return _d.fromisoformat(str(t).strip().replace(' ', 'T')).replace(tzinfo=None) if t else None
    except ValueError:
        return None


def _late_entry(t, d) -> bool:
    """เข้าห้องตั้งแต่ 15:30 ของวันผ่าตัด d หรือข้ามไปวันถัดไป"""
    x = _naive(t)
    if x is None:
        return False
    return x.date().isoformat() > d or x.hour * 60 + x.minute >= 15 * 60 + 30


def _norm_proc(s) -> str:
    import re as _re
    return _re.sub(r'[^0-9a-zก-๙]+', ' ', str(s or '').lower()).strip()


def _pair_group(grp, logs, d):
    """👥 1 ธ.ค. 2026 (มุกกี้เคาะ): จับคู่แถว intraop ของผู้ป่วยคนเดียวในวันเดียว กับแถวข้อมูลวิจัย
    1 ต่อ 1 = จับคู่ตามเดิม · มากกว่านั้น = เลือกชุดคู่ที่ต้นทุนรวมต่ำสุด
      ต้นทุน = ห่างของเวลาเข้าห้อง (นาที : เวลาจากปุ่มบนบอร์ด ไม่มีใช้เวลานัด · TF ไม่มีเวลา = 120)
             + หัตถการไม่ตรง (สูงสุด 240) + ห้องไม่ตรง (60)
    คืน [(แถว intraop, แถวข้อมูลวิจัย)] · แถวที่เหลือไม่ได้คู่ = ไม่อยู่ในข้อมูลวิจัย"""
    if not grp or not logs:
        return []
    if len(grp) == 1 and len(logs) == 1:
        return [(grp[0], logs[0])]
    import difflib as _dl
    import itertools as _it

    def cost(r, lg):
        c = 0.0
        t_in = _naive(r[4])
        t_lg = _naive(lg[3])
        if t_lg is None and lg[4] and str(lg[4]) != '23:55':
            t_lg = _naive(f"{d} {lg[4]}:00")
        c += min(abs((t_in - t_lg).total_seconds()) / 60, 720) if (t_in and t_lg) else 120
        a, b = _norm_proc(r[6]), _norm_proc(lg[5])
        c += (1 - _dl.SequenceMatcher(None, a, b).ratio()) * 240 if (a and b) else 120
        try:
            if r[7] and lg[6] is not None and int(float(r[7])) != int(lg[6]):
                c += 60
        except (TypeError, ValueError):
            pass
        return c

    if len(grp) > 6 or len(logs) > 6:          # ผิดปกติมาก ไม่เดา
        return []
    best, best_c = [], None
    if len(grp) <= len(logs):
        for perm in _it.permutations(range(len(logs)), len(grp)):
            tot = sum(cost(grp[i], logs[j]) for i, j in enumerate(perm))
            if best_c is None or tot < best_c:
                best_c, best = tot, [(grp[i], logs[j]) for i, j in enumerate(perm)]
    else:
        for perm in _it.permutations(range(len(grp)), len(logs)):
            tot = sum(cost(grp[i], logs[j]) for j, i in enumerate(perm))
            if best_c is None or tot < best_c:
                best_c, best = tot, [(grp[i], logs[j]) for j, i in enumerate(perm)]
    return best


def run(path, apply=False):
    """🌐 24 พ.ย. 2026 (มุกกี้สั่ง: อัปโหลด intraop จากเครื่อง รพ. ผ่านหน้าเว็บ): แกนเดียวกับที่สั่งจาก PowerShell
    แยกออกจาก main() ให้หน้าเว็บ (research_upload_panel) เรียกได้ · คืนสรุปเป็น dict
    apply=False = ดูผลอย่างเดียว ไม่เขียนฐานข้อมูล"""
    rows = _read_rows(path)
    print(f"อ่านไฟล์ได้ {len(rows)} แถวที่ข้อมูลครบ")
    # 👥 1 ธ.ค. 2026 (มุกกี้เคาะ): ผู้ป่วยมีมากกว่า 1 แถวในวันเดียวมี 2 กรณี
    #    ① ข้อมูลซ้ำ (HIS ผิดพลาด : เวลาเข้า ออกห้องตรงกันทุกอย่าง) → เก็บแถวเดียว
    #    ② ผ่า 2 รอบจริง (เกิดน้อย) → จับคู่กับแถวข้อมูลวิจัยด้วยเวลาและหัตถการ (_pair_group)
    #    เดิม (22 พ.ย. 2026) ข้ามทั้งคู่
    import collections as _col
    _seen, _uniq, _dup = set(), [], 0
    for r in rows:
        _k = (r[0], r[1], r[2], r[4], r[5])
        if _k in _seen:
            _dup += 1
            continue
        _seen.add(_k)
        _uniq.append(r)
    rows = _uniq
    if _dup:
        print(f"ตัดแถวข้อมูลซ้ำ (เวลาเข้า ออกห้องตรงกัน) {_dup} แถว")
    _groups = _col.OrderedDict()
    for r in rows:
        _groups.setdefault((r[0], r[1]), []).append(r)
    _multi = sum(1 for v in _groups.values() if len(v) > 1)
    if _multi:
        print(f"ผู้ป่วยที่ผ่ามากกว่า 1 ครั้งในวันเดียว {_multi} ราย : จับคู่ด้วยเวลาและหัตถการ")

    from main_or_db import get_conn, _now
    from datetime import datetime as _dtm2

    def _bkk(ts):
        """'YYYY-MM-DD HH:MM:SS' → รูปแบบเดียวกับเวลาที่ปุ่มบนบอร์ดบันทึก (ISO เวลาไทย)"""
        return (ts.replace(' ', 'T') + '+07:00') if ts else None

    conn = get_conn()
    matched, updated, filled, missed, tf_cut = 0, 0, 0, [], 0
    try:
        # 🏷️ 23 พ.ย. 2026 (มุกกี้สั่ง เติมย้อนหลังจาก intraop ให้เคสที่ไม่มีใครกดปุ่ม): time_source บอกที่มาของเวลา
        #    ว่าง = เวลาจากปุ่มบนบอร์ด · 'his' = เติมจากไฟล์ intraop (ลงเวลาแบบปัดกลม ควรรายงานแยก)
        _has_src = False
        try:
            from main_or_db import _table_columns
            _has_src = 'time_source' in _table_columns(conn, 'research_case_log')
            if apply and not _has_src:
                conn.execute("ALTER TABLE research_case_log ADD COLUMN time_source TEXT")
                conn.commit()
                _has_src = True
        except Exception as _ax:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"เพิ่มคอลัมน์ time_source ไม่สำเร็จ (เติมเวลาได้ แต่ไม่มีป้ายที่มา): {_ax}")
        try:
            from main_or_db import _table_columns as _tc2
            _has_ovr = bool(_tc2(conn, 'override_log'))
            _has_oc = 'outcome' in _tc2(conn, 'research_case_log')
        except Exception:
            _has_ovr = _has_oc = False
        cleared = 0
        _pairs = []
        for (hh, d), grp in _groups.items():
            logs = [tuple(x) for x in conn.execute(
                "SELECT id, actual_or_min, actual_source, entered_or_at, sched_time, "
                "procedure_name, room_no, case_ref FROM research_case_log "
                "WHERE log_date=? AND hn_hash=?", (d, hh)).fetchall()]
            got = _pair_group(grp, logs, d)
            used = {id(r) for r, _ in got}
            for r in grp:
                if id(r) not in used:
                    missed.append((d, hh[:6]))
            _pairs.extend(got)
        for (hh, d, dur, arr_ts, in_ts, out_ts, _pr, _rm), row in _pairs:
            _id, old, _src, _entered = row[0], row[1], row[2], row[3]
            # 🕒 1 ธ.ค. 2026 (มุกกี้เคาะ): TF ที่เข้าห้องจริงตั้งแต่ 15:30 ไม่นับเป็นเคสวิจัย → ลบแถว
            if str(row[4] or '') == '23:55' and _late_entry(_entered or in_ts, d):
                tf_cut += 1
                print(f"  {d} · {hh[:6]}… : TF เข้าห้องหลัง 15:30 : ตัดออกจากข้อมูลวิจัย"
                      + ("" if apply else "  (dry-run)"))
                if apply:
                    conn.execute("DELETE FROM research_case_log WHERE id=?", (_id,))
                    if row[7] and _has_ovr:
                        conn.execute("DELETE FROM override_log WHERE case_ref=?", (row[7],))
                continue
            matched += 1
            _fill = bool(in_ts) and not _entered          # ไม่มีเวลาเข้าห้องจากปุ่ม = ไม่มีใครกด
            print(f"  {d} · {hh[:6]}… : {old if old is not None else '-'} → {dur} นาที"
                  + (" · เติมเวลาจาก HIS" if _fill else "") + ("" if apply else "  (dry-run)"))
            if _fill:
                filled += 1
            if apply:
                conn.execute(
                    "UPDATE research_case_log SET actual_or_min=?, "
                    "actual_source='csv', csv_updated_at=? WHERE id=?",
                    (dur, str(_now()), _id))    # 🐛 23 พ.ย. 2026: _now() คืนข้อความอยู่แล้ว เดิมเรียก .isoformat() จะล้มตอน --apply
                if _fill:
                    wait = None
                    if arr_ts:
                        wait = int((_dtm2.fromisoformat(in_ts) - _dtm2.fromisoformat(arr_ts)
                                    ).total_seconds() // 60)
                        if not (0 <= wait <= 720):     # ติดลบหรือเกิน 12 ชม. = ลงเวลาผิด ไม่เติมเวลามาถึง
                            wait, arr_ts = None, None
                    conn.execute(
                        "UPDATE research_case_log SET arrived_holding_at=?, entered_or_at=?, "
                        "exited_or_at=?, wait_holding_min=? WHERE id=?",
                        (_bkk(arr_ts), _bkk(in_ts), _bkk(out_ts), wait, _id))
                    if _has_src:
                        conn.execute("UPDATE research_case_log SET time_source='his' WHERE id=?", (_id,))
                # 🏷️ 1 ธ.ค. 2026 (ผู้ตรวจโค้ดทัก): จับคู่เวลาจริงได้ = ผ่าจริง → ล้างป้ายเลื่อน/ยกเลิกที่เคยติดไว้
                if _has_oc:
                    cleared += conn.execute(
                        "UPDATE research_case_log SET outcome=NULL, outcome_at=NULL "
                        "WHERE id=? AND outcome='cancel_postpone'", (_id,)).rowcount or 0
                updated += 1
        if apply:
            conn.commit()
    finally:
        conn.close()

    if apply and cleared:
        print(f"\nล้างป้ายเลื่อน/ยกเลิกของเคสที่จับคู่เวลาจริงได้ : {cleared} เคส")
    if tf_cut:
        print(f"\nเคส TF ที่เข้าห้องหลัง 15:30 ตัดออกจากข้อมูลวิจัย : {tf_cut} เคส")
    print(f"\nเคสที่ไม่มีใครกดปุ่ม เติมเวลามาถึง เข้าห้อง ออกห้อง จาก HIS : {filled} เคส")
    print(f"\nจับคู่ได้ {matched}/{len(rows)} แถว · "
          + (f"เขียนจริง {updated} แถว ✅" if apply
             else "ยังไม่เขียน (เติม --apply เพื่อเขียนจริง)"))
    if missed:
        print(f"ไม่เจอคู่ {len(missed)} แถว (เคสอาจไม่อยู่บนบอร์ดวันนั้น "
              f"หรือ hn_salt ไม่ตรงกัน): {missed[:5]}{'…' if len(missed) > 5 else ''}")
    return {'rows': len(rows), 'dup': _dup, 'multi': _multi, 'tf_cut': tf_cut,
            'matched': matched, 'updated': updated,
            'filled': filled, 'missed': len(missed), 'applied': bool(apply),
            'dates': sorted({r[1] for r in rows})}


def mark_not_in_file(path, apply=False):
    """🚫 24 พ.ย. 2026 (มุกกี้สั่ง: "อันไหนจับคู่ไม่ได้ก็เป็นเลื่อน/ยกเลิกไป")
    เคสในข้อมูลวิจัยของวันที่อยู่ในไฟล์ ที่ไม่พบในไฟล์ intraop = ไม่ได้ผ่าวันนั้น → outcome = 'cancel_postpone'
    (รวมเลื่อนกับยกเลิกเป็นป้ายเดียว · จะแยกทีหลังก็ใช้ mark_cancel_postpone.py ทับได้)
    กันติดป้ายผิด 4 ชั้น
      1. เฉพาะวันที่ผ่านไปแล้ว (ก่อนวันนี้ เวลาไทย) : ไฟล์ของวันนี้ยังไม่ครบวัน
      2. วันนั้นต้องจับคู่ได้อย่างน้อย 1 เคส : จับคู่ไม่ได้เลย = ไฟล์ผิดวันหรือรหัสจับคู่ไม่ตรง ไม่แตะ
      3. ข้ามแถวที่มีเวลาจริงแล้ว มีป้ายผลอยู่แล้ว หรือไม่มีรหัสจับคู่ HN
         + 1 ธ.ค. 2026 : ข้ามแถวที่มีคนกดปุ่มบนบอร์ดแล้ว (มีเวลามาถึง เข้าห้อง หรือออกห้อง)
      4. ผู้ป่วยที่อยู่ในไฟล์ (รวมคนที่ผ่ามากกว่า 1 ครั้ง) ไม่ถูกติดป้าย
         + 1 ธ.ค. 2026 : นับทุกแถวที่มีเวลาเข้าหรือออกห้อง แม้เวลารวมผิดปกติ
      5. 1 ธ.ค. 2026 : ติดป้ายเฉพาะห้องที่มีอยู่ในไฟล์ของวันนั้น (กันไฟล์ export มาไม่ครบทุกห้อง)
    คืน [(วันที่, ห้อง, เวลานัด, หัตถการ)] ของแถวที่ติดป้าย (apply=False = รายการที่จะติด ยังไม่เขียน)"""
    from datetime import datetime as _d, timezone as _tz, timedelta as _td
    pres = []
    _read_rows(path, pres)
    by_day, rooms_day = {}, {}
    for hh, d, rm in pres:
        by_day.setdefault(d, set()).add(hh)
        try:
            rooms_day.setdefault(d, set()).add(int(float(rm)))
        except (TypeError, ValueError):
            pass
    today = _d.now(_tz(_td(hours=7))).date().isoformat()
    from main_or_db import get_conn, _now, _table_columns
    conn = get_conn()
    out = []
    try:
        has = 'outcome' in _table_columns(conn, 'research_case_log')
        if apply and not has:
            conn.execute("ALTER TABLE research_case_log ADD COLUMN outcome TEXT")
            conn.execute("ALTER TABLE research_case_log ADD COLUMN outcome_at TEXT")
            conn.commit()
            has = True
        _oc = 'outcome' if has else 'NULL'
        for d, hs in sorted(by_day.items()):
            if d >= today:
                continue
            rws = [tuple(x) for x in conn.execute(
                f"SELECT id, room_no, sched_time, procedure_name, hn_hash, actual_or_min, {_oc}, "
                f"arrived_holding_at, entered_or_at, exited_or_at "
                f"FROM research_case_log WHERE log_date=?", (d,)).fetchall()]
            if not any(x[4] in hs for x in rws):
                continue
            _rooms = rooms_day.get(d)
            for x in rws:
                if any(x[7:10]):                                  # มีคนกดปุ่มแล้ว = ไม่ใช่เลื่อน/ยกเลิก
                    continue
                if _rooms and x[1] is not None and int(x[1]) not in _rooms:
                    continue                                      # ห้องนี้ไม่อยู่ในไฟล์ : ไม่รู้ ไม่ติดป้าย
                if x[5] is None and x[4] and x[4] not in hs and not str(x[6] or '').strip():
                    out.append((d, x[1], x[2], x[3]))
                    if apply:
                        conn.execute("UPDATE research_case_log SET outcome=?, outcome_at=? WHERE id=?",
                                     ('cancel_postpone', str(_now()), x[0]))
        if apply:
            conn.commit()
    finally:
        conn.close()
    return out


if __name__ == '__main__':
    main()
