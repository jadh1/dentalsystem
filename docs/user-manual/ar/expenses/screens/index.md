---
module: expenses
screen: index
route: /expenses
related_endpoints:
  - GET /api/v1/expenses
  - GET /api/v1/expenses/monthly-totals
  - POST /api/v1/expenses
  - PATCH /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/corrections
  - POST /api/v1/expenses/{expense_id}/mark-paid
  - POST /api/v1/expenses/{expense_id}/mark-unpaid
  - DELETE /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts/{receipt_id}/download
related_permissions:
  - expenses.read
  - expenses.write
related_paths:
  - backend/app/modules/expenses/frontend/pages/expenses/index.vue
  - backend/app/modules/expenses/frontend/components/CorrectExpenseModal.vue
  - backend/app/modules/expenses/frontend/components/ExpenseReceiptsModal.vue
last_verified_commit: 54c6eff1
---

# قائمة المصروفات

تتبّع التكاليف المكتبية الثابتة والمتكررة — الإيجار، المرافق،
الرواتب، المستلزمات، المعدات، التأمين، الصيانة، وأخرى.

## الصلاحيات

- الوحدة **مخصصة للمدير فقط افتراضياً**؛ يمكن للعيادة منح صلاحيتي
  `expenses.read` / `expenses.write` لأدوار أخرى من واجهة إدارة
  الوحدات.
- `expenses.read` — عرض القائمة والإجماليات الشهرية.
- `expenses.write` — إضافة وتصحيح وتحديد كمدفوع/غير مدفوع وحذف
  المصروفات.

## ما تقوم به هذه الشاشة

- **تصفية** القائمة حسب الفئة.
- **إضافة مصروف** — يفتح نافذة للفئة والمبلغ والتاريخ ووصف اختياري.
- **الإجماليات الشهرية** — شارة واحدة لكل فئة للشهر الحالي.
- تعرض كل حركة **طريقة الدفع** (نقداً، تحويل بنكي، بطاقة، شيك، أخرى)
  و**الحالة** (شارة مدفوع/غير مدفوع).
- **تحديد كمدفوع / غير مدفوع** — يبدّل حالة المصروف.
- **تصحيح** — يفتح تصحيحاً مدققاً (الفئة، المبلغ، التاريخ، طريقة
  الدفع؛ السبب مطلوب). يُسجَّل كل تصحيح بشكل دائم، وليس كتابة فوق
  البيانات بصمت.
- **الإيصالات** — رفع إيصال بصيغة PDF/JPEG/PNG وتنزيل أي إيصال تم
  رفعه مسبقاً. الإيصالات للإضافة فقط — لا يوجد استبدال أو حذف.
- **الحركات المُنشأة تلقائياً** (التي تم إنشاؤها من رسوم تسوية في
  الخزينة) تعرض شارة **تم إنشاؤه تلقائياً** بدلاً من أي زر إجراء — لا
  يمكن تصحيحها أو تحديدها كمدفوعة/غير مدفوعة أو حذفها من هذه الشاشة
  إطلاقاً.
- **الحذف** لكل حركة، خلف صلاحية `expenses.write`، مع تأكيد قبل أي
  حذف. غير متاح للحركات المُنشأة تلقائياً.
- **التصفح بالصفحات** — من جهة الخادم، 20 حركة لكل صفحة.
