# Assets

คลัง asset ที่ station ใช้ซ้ำระหว่างสร้างภาพ

## โครงสร้าง

```text
brand/      โลโก้และ brand asset ของเว็บไซต์
Brand Logo/ broker logo หลัก ให้ตรวจจากโฟลเดอร์นี้ก่อน
Brokers logo/ broker logo fallback/ของเดิม
License/    license/regulator icon ที่ใช้ซ้ำหลายงาน
คน/        ภาพบุคคลสำหรับใช้เป็น visual support ตามความเหมาะสม
```

## กฎ

- ใช้ `assets/` เฉพาะ asset กลางที่ใช้ซ้ำ เช่น logo เว็บ, broker logo และ license/regulator icon
- เวลาเลือก broker logo ให้ดูจาก `assets/Brand Logo/` ก่อน แล้วค่อย fallback ไป `assets/Brokers logo/` หรือ source asset ที่ payload/manifest ระบุ
- Broker logo ไม่ต้องเป็น transparent แล้ว แต่ต้องเป็น asset/source จริงและ faithful ต่อแบรนด์ ห้ามให้ Imagegen วาดโลโก้ใหม่จากความจำหรือใช้โลโก้ generic
- ใช้ภาพบุคคลใน `assets/คน/` หรือ `Assets/คน/` ได้ตามสมควรเพื่อเสริมบริบทของภาพ แต่ห้ามใช้แทนหลักฐานจริงหรือทำให้เกิด claim ใหม่
- รูปภาพประกอบของแต่ละงานให้วางใน `Input/image/`
- ห้ามให้ Imagegen redraw logo หรือ license/regulator icon สำคัญแทนไฟล์จริง
