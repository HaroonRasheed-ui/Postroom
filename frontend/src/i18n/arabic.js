/**
 * Arabic interface (B-20). The person picks English or العربية in the sidebar; the choice is kept on this device.
 * In Arabic the whole page runs right to left, and interface text (menus, headings, buttons, labels) is shown in
 * Arabic. Content people write or that Taslim writes for them (briefs, captions, names) is never touched: only
 * text that exactly matches an interface string below is translated.
 */

export const AR = {
  // Navigation and shell
  Dashboard: "لوحة التحكم",
  Calendar: "التقويم",
  "Content history": "سجل المحتوى",
  "Content History": "سجل المحتوى",
  "Social accounts": "حسابات التواصل",
  "Social Accounts": "حسابات التواصل",
  "Settings & security": "الإعدادات والأمان",
  "Admin console": "لوحة الإدارة",
  "Control center": "مركز التحكم",
  "Platform setup": "إعداد المنصات",
  "Platform Setup": "إعداد المنصات",
  "Log out": "تسجيل الخروج",
  Notifications: "الإشعارات",
  "Mark all read": "تعليم الكل كمقروء",
  "All caught up": "لا جديد",
  "New notifications will appear here.": "ستظهر الإشعارات الجديدة هنا.",
  "Create for a channel": "إنشاء لقناة",
  "Create content": "إنشاء محتوى",
  "Create a post": "إنشاء منشور",
  "New image post": "منشور صورة جديد",
  "New video": "فيديو جديد",
  "Loading workspace…": "جارٍ تحميل مساحة العمل…",
  "Exit client view": "الخروج من عرض العميل",
  Workspace: "مساحة العمل",
  Main: "الرئيسية",
  Help: "المساعدة",
  Support: "الدعم",
  Terms: "الشروط",
  Privacy: "الخصوصية",
  "Getting started": "البداية",
  "Your plan": "باقتك",
  "AI credits": "رصيد الذكاء الاصطناعي",
  "AI credits available": "الرصيد المتاح",
  "Need more credits?": "تحتاج رصيداً إضافياً؟",
  "Ask my admin": "اطلب من المسؤول",
  "Used this month": "المستخدم هذا الشهر",
  "Reserved now": "محجوز الآن",
  "Extra (never expire)": "إضافي (لا ينتهي)",
  Credits: "الرصيد",
  credits: "رصيد",
  Account: "الحساب",
  "Your content at a glance": "نظرة على محتواك",
  "Everything you've made and published": "كل ما أنشأته ونشرته",
  "Nothing planned here yet. Approve a post or video, then choose Schedule to place it on the calendar.":
    "لا يوجد شيء مخطط بعد. اعتمد منشوراً أو فيديو ثم اختر الجدولة لوضعه في التقويم.",
  "Photos & Videos": "صور وفيديو",
  Videos: "فيديوهات",
  Video: "فيديو",
  Photos: "صور",
  Delete: "حذف",
  "Edit & Publish": "تعديل ونشر",
  "Version history": "سجل النسخ",
  "Hide history": "إخفاء السجل",
  "Reuse this brief": "إعادة استخدام الوصف",
  "Performance: not available yet": "الأداء: غير متاح بعد",
  "Versions from this brief": "النسخ من هذا الوصف",
  "Open this version": "فتح هذه النسخة",
  "Not approved": "غير معتمد",
  "Not approved yet": "لم يُعتمد بعد",
  "Edited after approval": "عُدّل بعد الاعتماد",
  "Publish to LinkedIn": "النشر على لينكدإن",
  "Publish to Facebook": "النشر على فيسبوك",
  "Publish to Instagram": "النشر على إنستغرام",
  "Publish to X": "النشر على إكس",
  "Suggest a plan": "اقترح خطة",
  "Costs and limits this month": "التكاليف والحدود هذا الشهر",
  "Channel readiness": "جاهزية القنوات",

  // Login
  "Email or username": "البريد الإلكتروني أو اسم المستخدم",
  Password: "كلمة المرور",
  "Forgot password?": "نسيت كلمة المرور؟",
  "Log in": "تسجيل الدخول",
  "Sign up": "إنشاء حساب",
  "New to Taslim?": "جديد على تسليم؟",
  "Back to Log in": "العودة لتسجيل الدخول",
  "Verification code": "رمز التحقق",

  // Channels
  LinkedIn: "لينكدإن",
  Facebook: "فيسبوك",
  Instagram: "إنستغرام",
  TikTok: "تيك توك",
  "X (Twitter)": "إكس (تويتر)",
  "All channels": "كل القنوات",
  "All Platforms": "كل المنصات",
  Channel: "القناة",
  Channels: "القنوات",

  // Statuses
  Connected: "متصل",
  "Not connected": "غير متصل",
  "Needs reconnect": "يحتاج إعادة ربط",
  "Not set up yet": "لم يُعدّ بعد",
  Reconnect: "إعادة الربط",
  Disconnect: "قطع الاتصال",
  Published: "منشور",
  "Not published": "لم يُنشر",
  "Partly published": "نُشر جزئياً",
  Publishing: "جارٍ النشر",
  Scheduled: "مجدول",
  Cancelled: "ملغى",
  Failed: "فشل",
  Ready: "جاهز",
  "In progress": "قيد التنفيذ",
  Expired: "منتهي",
  Approved: "معتمد",
  "All statuses": "كل الحالات",
  All: "الكل",
  Status: "الحالة",

  // Create: image post
  "Describe the post": "صف المنشور",
  "Post idea": "فكرة المنشور",
  "Optional. Leave blank to write from your company profile.": "اختياري. اتركه فارغاً للكتابة من ملف شركتك.",
  "Language and format": "اللغة والتنسيق",
  Language: "اللغة",
  English: "الإنجليزية",
  Arabic: "العربية",
  "English and Arabic": "الإنجليزية والعربية",
  "Image format": "مقاس الصورة",
  "Publish to": "النشر إلى",
  "Generate and review": "إنشاء ومراجعة",
  "Generate post": "إنشاء المنشور",
  "Generating…": "جارٍ الإنشاء…",
  Caption: "النص",
  "Approve caption": "اعتماد النص",
  "Edit caption": "تعديل النص",
  "Download image": "تنزيل الصورة",
  "Regenerate image": "صورة جديدة",
  "Regenerating image…": "جارٍ إنشاء صورة جديدة…",
  "Published to LinkedIn": "نُشر على لينكدإن",
  "Two different prices": "سعران مختلفان",
  "Posting as": "النشر باسم",
  "Add or edit text on the picture": "إضافة نص على الصورة أو تعديله",
  "Use my own photo": "استخدم صورتي",
  Headline: "العنوان",
  "Second line": "السطر الثاني",
  Price: "السعر",
  Position: "الموضع",
  Top: "أعلى",
  Middle: "الوسط",
  Bottom: "أسفل",
  "Text size": "حجم النص",
  Small: "صغير",
  Medium: "متوسط",
  Large: "كبير",
  "Apply text": "تطبيق النص",
  "Remove text": "إزالة النص",
  "Placing text…": "جارٍ وضع النص…",
  Optional: "اختياري",

  // Scheduling and calendar
  "Schedule for later": "جدولة لاحقاً",
  Schedule: "جدولة",
  "Scheduling…": "جارٍ الجدولة…",
  "Date and time (Riyadh time)": "التاريخ والوقت (بتوقيت الرياض)",
  "Planned and published posts, in Riyadh time.": "المنشورات المخططة والمنشورة، بتوقيت الرياض.",
  "Needs attention": "يحتاج انتباهاً",
  "Week view": "عرض الأسبوع",
  "Month view": "عرض الشهر",
  Today: "اليوم",
  Retry: "إعادة المحاولة",
  Move: "نقل",
  Cancel: "إلغاء",
  Save: "حفظ",
  Close: "إغلاق",
  Download: "تنزيل",
  Previous: "السابق",
  Next: "التالي",
  Sun: "الأحد",
  Mon: "الاثنين",
  Tue: "الثلاثاء",
  Wed: "الأربعاء",
  Thu: "الخميس",
  Fri: "الجمعة",
  Sat: "السبت",
  "Last confirmed live post": "آخر منشور مؤكد",
  "Publishes automatically": "ينشر تلقائياً",

  // Dashboard and plan
  "Two-week content plan": "خطة محتوى لأسبوعين",
  "Content plan": "خطة المحتوى",
  "Recent activity": "النشاط الأخير",
  "Nothing yet.": "لا شيء بعد.",
  "Published Posts": "المنشورات",
  "Generated Videos": "الفيديوهات",
  "Waiting for your approval": "بانتظار موافقتك",
  "Nothing changes until you approve.": "لا يتغير شيء حتى توافق.",

  // Profile and offers
  "Services, offers and approved facts": "الخدمات والعروض والحقائق المعتمدة",
  "Add an offer": "إضافة عرض",
  "Remove this offer": "حذف هذا العرض",
  "Approved facts": "الحقائق المعتمدة",
  "Your profile": "ملفك",
  "What you do": "ماذا تقدم",
  "Who you serve": "من تخدم",
  "What you offer": "عرضك",
  "A proof point": "دليل",
  Website: "الموقع الإلكتروني",
  "Brand colours": "ألوان العلامة",
  "Current password": "كلمة المرور الحالية",
  "New password": "كلمة المرور الجديدة",
  "Confirm new password": "تأكيد كلمة المرور الجديدة",

  // Video
  "Describe the video": "صف الفيديو",
  "Length and format": "المدة والتنسيق",
  "Voice, subtitles and music": "الصوت والترجمة والموسيقى",
  "More options": "خيارات أكثر",
  "Advanced Settings": "إعدادات متقدمة",
  "Realistic Video": "فيديو واقعي",
  "Animated Video": "فيديو متحرك",
  "Talking presenter": "مقدّم متحدث",
  "Choose a style": "اختر النمط",
  Duration: "المدة",
  Format: "التنسيق",
  Voice: "الصوت",
  Voiceover: "التعليق الصوتي",
  "No voiceover": "بدون تعليق صوتي",
  "Arabic voiceover": "تعليق صوتي عربي",
  "English voiceover": "تعليق صوتي إنجليزي",
  "Subtitles on the video": "الترجمة على الفيديو",
  "Background music": "موسيقى الخلفية",
  "Caption and hashtags": "النص والوسوم",
  "Try another caption": "نص آخر",
  "Connect account": "ربط الحساب",
  "Share manually": "مشاركة يدوية",
  "Download MP4": "تنزيل الفيديو",
  "Where each clip comes from": "مصدر كل مقطع",
  "Approve video and caption": "اعتماد الفيديو والنص",
  Male: "ذكر",
  Female: "أنثى",
  Quality: "الجودة",
  "Scene plan": "خطة المشاهد",
  Progress: "التقدم",
};

const SKIP = new Set(["TEXTAREA", "INPUT", "SCRIPT", "STYLE", "CODE", "PRE"]);

export function getUiLanguage() {
  try {
    return localStorage.getItem("taslim_ui_lang") === "ar" ? "ar" : "en";
  } catch {
    return "en";
  }
}

export function setUiLanguage(lang) {
  try {
    localStorage.setItem("taslim_ui_lang", lang === "ar" ? "ar" : "en");
  } catch {
    // storage unavailable: the choice lasts for this page only
  }
  window.location.reload();
}

function translateNode(node) {
  if (node.nodeType === Node.TEXT_NODE) {
    const raw = node.nodeValue;
    const key = raw.trim();
    if (!key || !AR[key]) return;
    const parent = node.parentElement;
    if (!parent || SKIP.has(parent.tagName) || parent.closest("[data-no-translate],[contenteditable]")) return;
    node.nodeValue = raw.replace(key, AR[key]);
    return;
  }
  if (node.nodeType !== Node.ELEMENT_NODE || SKIP.has(node.tagName)) {
    if (node.nodeType === Node.ELEMENT_NODE && node.tagName === "INPUT") {
      const ph = node.getAttribute("placeholder");
      if (ph && AR[ph]) node.setAttribute("placeholder", AR[ph]);
    }
    return;
  }
  if (node.closest?.("[data-no-translate]")) return;
  for (const attr of ["title", "aria-label", "placeholder"]) {
    const v = node.getAttribute?.(attr);
    if (v && AR[v]) node.setAttribute(attr, AR[v]);
  }
  node.childNodes.forEach(translateNode);
}

/** Start the Arabic interface when chosen. Returns a stop function. */
export function startArabicInterface() {
  if (getUiLanguage() !== "ar") return () => {};
  document.documentElement.setAttribute("dir", "rtl");
  document.documentElement.setAttribute("lang", "ar");
  translateNode(document.body);
  const obs = new MutationObserver((list) => {
    for (const m of list) {
      if (m.type === "characterData") translateNode(m.target);
      m.addedNodes.forEach(translateNode);
    }
  });
  obs.observe(document.body, { childList: true, subtree: true, characterData: true });
  return () => obs.disconnect();
}
