# README โรงงาน WCB

คู่มือสั้นสำหรับสั่งงานโรงงานทำภาพ WCB ใน Codex

## 1. สร้าง Thread Agent ถาวร

ใช้เมื่อต้องตั้งโรงงานใหม่ หรือหมุน Thread Agent ใหม่

```text
สร้าง Thread Agent ถาวรสำหรับโรงงาน WCB
สร้างเฉพาะ Agent00, Agent01, Agent02, Agent02A, Agent02B, Agent02C, Agent04, Agent05, Agent06, Agent07
ใช้ไฟล์ .codex/agents/*.toml
รอทุก Agent ตอบ STANDBY
บันทึก thread_id ลง config/wcb_factory.json
ตรวจ preflight ให้ PASS
```

ถ้าจะหมุนเฉพาะบางตัว:

```text
หมุน Thread Agent06 และ Agent04
รอ STANDBY
อัปเดต config/wcb_factory.json
archive Thread เก่า
```

## 2. หน้าที่ Agent

| Agent | หน้าที่ |
|---|---|
| Agent00 | Project Manager คุมงานทั้งโรงงาน เปิดงาน ส่งต่อ ปิดงาน |
| Agent01 | ตรวจ Prompt, Brief, Notes, Asset ก่อนผลิต |
| Agent02 | Controller งาน review/article แบ่งงานให้ Producer |
| Agent02A | Producer lane 1 สร้างภาพตาม Prompt ที่ได้รับ |
| Agent02B | Producer lane 2 สร้างภาพตาม Prompt ที่ได้รับ |
| Agent02C | Producer lane 3 สร้างภาพตาม Prompt ที่ได้รับ |
| Agent05 | ผลิตภาพข่าวหรือภาพ cover |
| RESIZE_SCRIPT | resize/crop ภาพเป็น 1024x576 |
| LOGO_SCRIPT | วางโลโก้ WCB เฉพาะงาน review/article |
| Agent06 | ตรวจภาษาบนภาพ |
| Agent07 | ตรวจบริบทข่าวให้ตรง headline/source |
| Agent04 | QC ภาพขั้นสุดท้าย |
| MCP_WEBP_EXPORT | export เป็น WebP |
| PM_FINAL | Agent00 ปิดงาน ย้ายไฟล์ ทำรายงาน cleanup |

## 3. คำสั่งรันโรงงาน

งาน review:

```text
รันโรงงาน job_type=review จาก input/<ชื่อโฟลเดอร์งาน>
```

งาน article image:

```text
รันโรงงาน job_type=article_image จาก input/<ชื่อโฟลเดอร์งาน>
```

งานข่าว:

```text
รันโรงงาน job_type=news จาก input/<ชื่อโฟลเดอร์งาน>
```

งาน cover:

```text
รันโรงงาน job_type=cover จาก input/<ชื่อโฟลเดอร์งาน>
```

งาน resize ภาพข่าวที่มีอยู่แล้ว:

```text
รันโรงงาน job_type=news_resize จาก input/<ชื่อโฟลเดอร์งาน>
```

## เส้นทางงานหลัก

Review / Article:

```text
Agent01 -> Agent02 -> Resize -> Logo -> Agent06 -> Agent04 -> WebP -> Final
```

News / Cover:

```text
Agent01 -> Agent05 -> Resize -> Agent06 -> Agent07 -> Agent04 -> WebP -> Final
```

News Resize:

```text
Agent01 -> Resize -> Agent06 -> Agent07 -> Agent04 -> WebP -> Final
```

## ไฟล์ที่ได้หลังจบงาน

- ภาพ WebP และ Brief: `output/`
- Prompt ที่ทำแล้ว: `Prompt ทำแล้ว/`
- รายงานคนอ่าน: `งานทำแล้วรายงานคน/`
- รายงานโทเคน: `โทเคนรายงาน/`

## กฎสั้น ๆ

- สั่งงานผ่าน Agent00
- อย่าข้าม Agent ในสายพาน
- หนึ่ง Prompt สร้างหนึ่งภาพ
- QC ต้องผ่าน Agent04 ก่อน export
- อย่าแก้ `config/wcb_factory.json` เองถ้าไม่ได้ตั้งใจหมุน Thread

