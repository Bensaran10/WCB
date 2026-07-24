# Run / Commit Note — News Batch 20260724

วันที่บันทึก: 2026-07-24  
ช่วงรันโดยประมาณ: 11:17–12:23 Asia/Bangkok  
Repo: `/Users/saransuw/Desktop/WCB`  
Git status: ไม่สามารถ commit ได้ เพราะ path นี้ไม่มี `.git`

## สรุปภาษาคน

รอบนี้เป็นการรันโรงงานข่าวทั้งหมดใน `input/News` รวม 7 งาน โดยใช้ route ข่าวครบสายพาน:

`Agent01 → Agent05 → RESIZE_SCRIPT → Agent06 → Agent07 → Agent04 → MCP_WEBP_EXPORT → PM_FINAL`

กฎสำคัญที่ปรับระหว่างรันคือให้ยึด `Target Country` เป็นตัวตัดสินภาษาบนภาพเท่านั้น เช่น `Target Country: China` หมายถึงรูปต้องใช้จีนตัวย่อ และไม่ต้องใช้/ไม่ต้องจำ `Target Language: English` สำหรับการตัดสินภาษาในภาพ

## ตารางสรุปรอบรัน

| Date | รายละเอียดการรัน | Model | ปรับแก้อะไรเพิ่ม | หลักคิดที่เพิ่ม/ลด | เวลาในการรัน | ผลลัพธ์ | repo | commit code | Model calls | Tokens รวม | ค่าใช้จ่าย |
|---|---|---|---|---|---|---|---|---|---:|---:|---:|
| 2026-07-24 | News batch 7 งาน: article1, 9, 17, 25, 33, 41, 49 | GPT-5.5 | ปรับกฎภาษา, re-init เป็น workflow `2026.07.24.4`, ซ่อมเฉพาะภาพที่เสียด้วย DELTA_RUN | เพิ่ม: `Target Country` คุมภาษา / ลด: ไม่ใช้ `Target Language` ใน decision | ~1 ชม. 06 นาที | FINAL_DONE ครบ 7 งาน | `/Users/saransuw/Desktop/WCB` | ยังไม่มี commit เพราะไม่มี `.git` | 1,034 | 116,029,668 | 3,245.17 THB |

## ตารางแยกตามงาน

| Job | Model | Calls | Tokens รวม | ค่าใช้จ่าย | Diagnosis | ผลลัพธ์ |
|---|---|---:|---:|---:|---|---|
| 20260724_article1_wcb | GPT-5.5 | 185 | 23,000,082 | 628.21 THB | WARNING | FINAL_DONE หลัง repair `AMD HELIOS` |
| 20260724_article9_wcb | GPT-5.5 | 188 | 18,287,911 | 541.89 THB | WARNING | FINAL_DONE |
| 20260724_article17_wcb | GPT-5.5 | 139 | 15,597,750 | 425.46 THB | NORMAL | FINAL_DONE |
| 20260724_article25_wcb | GPT-5.5 | 102 | 9,815,957 | 288.79 THB | NORMAL | FINAL_DONE |
| 20260724_article33_wcb | GPT-5.5 | 155 | 17,548,510 | 476.83 THB | NORMAL | FINAL_DONE หลัง repair รอบ 2 |
| 20260724_article41_wcb | GPT-5.5 | 146 | 18,776,759 | 532.00 THB | WARNING | FINAL_DONE หลัง repair `2026年第3季度` |
| 20260724_article49_wcb | GPT-5.5 | 119 | 13,002,699 | 351.99 THB | NORMAL | FINAL_DONE |

## สิ่งที่ปรับแก้เพิ่มในกฎ/ระบบ

- `AGENTS.md`: ระบุให้ `Target Country` คุมภาษาบนภาพเท่านั้น
- `config/wcb_factory.json`: bump workflow เป็น `2026.07.24.4`
- `.codex/skills/wcb-project-manager/SKILL.md`: ตัด logic เก่าที่อ้าง `Target Language`
- `scripts/wcb_fast_queue.py`: เพิ่มแนวคิด fast queue คือ stage หลายงาน แต่ dispatch ทีละ station เมื่อว่าง

## หลักคิดที่เพิ่ม/ลด

เพิ่ม:

- ภาพใช้ภาษาตาม `Target Country`
- fast queue = ต่อคิวไว ไม่ยัดพร้อมกัน
- repair เฉพาะ Prompt ที่เสีย
- final output ต้องใช้ locked filename จาก brief

ลด:

- ไม่ใช้ `Target Language` ในการตัดสินภาษาบนภาพ
- ไม่วนทั้ง batch เมื่อเสียภาพเดียว
- ไม่สร้าง preview/variant/contact sheet/backup image

## Token / cost assumptions

คำนวณจาก token reports ที่ archive แล้ว โดยใช้ pricing assumption ในรายงาน:

- USD/THB: 33.631
- Input: 5.00 USD / 1M tokens
- Cached input: 0.50 USD / 1M tokens
- Output: 30.00 USD / 1M tokens

หมายเหตุ: token report แสดง station model เป็น `unknown` แต่ session log และ config station ระบุ model เป็น `gpt-5.5`

## Git commit status

ยังไม่ได้ทำ Git commit เพราะ `/Users/saransuw/Desktop/WCB` ไม่ใช่ Git repository:

```text
fatal: not a git repository (or any of the parent directories): .git
```

ถ้าต้องการ commit จริง มี 2 ทางเลือก:

1. ระบุ repo ที่ถูกต้องให้ commit
2. อนุญาตให้ `git init` ที่ `/Users/saransuw/Desktop/WCB` แล้วค่อย commit เฉพาะไฟล์กฎ/สคริปต์/รายงาน ไม่รวม output artifacts
