---
module: expenses
last_verified_commit: 54c6eff1
---

# المصروفات

تتبّع التكاليف المكتبية الثابتة والمتكررة للعيادة: الإيجار، المرافق،
الرواتب، المستلزمات، المعدات، التأمين، الصيانة، وأخرى. يحمل كل مصروف
تاريخاً ووصفاً اختيارياً؛ يجمّع ملخص شهري الإجماليات حسب الفئة.

**حساس بشكل افتراضي**: يرى المدير فقط الوحدة في البداية (الإيجار
والرواتب قريبة من بيانات الرواتب). يمكن للعيادة منح صلاحيتي
`expenses.read` / `expenses.write` لأدوار أخرى من واجهة إدارة الوحدات.

## الشاشات

- [قائمة المصروفات](./screens/index.md): تصفية حسب الفئة، إنشاء
  مصروف، إجماليات شهرية حسب الفئة، تحديد كمدفوع/غير مدفوع، تصحيحات
  مدققة، رفع/تنزيل الإيصالات، والحذف مع التأكيد. تظهر أي حركة تم
  إنشاؤها تلقائياً من رسوم تسوية في الخزينة في وضع القراءة فقط بالكامل
  (بدون أي إجراء تصحيح/تحديد/حذف).

## الاستيراد من ملف CSV

`POST /api/v1/expenses/import.csv` (متعدد الأجزاء `file`،
`expenses.write`):

```bash
curl -X POST "https://clinic/api/v1/expenses/import.csv?dry_run=false" \
  -H "Authorization: Bearer $TOKEN" -F file=@expenses.csv
```

الأعمدة: `category*‎` (rent|utilities|salaries|supplies|equipment|
insurance|maintenance|other)، `amount*‎` (عدد عشري > 0، `.` أو `,`)،
`expense_date*‎` (YYYY-MM-DD أو DD/MM/YYYY)، `description`. الفاصل
`,` أو `;‎` (يُكتشف تلقائياً)، UTF-8، بحد أقصى 1000 سطر / 1 ميبيبايت.
الحفظ كلّه أو لا شيء. شكل التقرير: `{total, valid, created, errors}`.
