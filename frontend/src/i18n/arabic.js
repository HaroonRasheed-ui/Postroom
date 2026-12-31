/**
 * Arabic interface (B-20). The person picks English or العربية in the sidebar or on the sign-in page; the choice is
 * kept on this device. The layout stays exactly as it is: only the words change. Every screen is covered, client
 * and admin: the reviewed dictionary below first, then any other interface text is translated once on the server
 * (cached) and kept here too. Technical terms keep the English beside the Arabic. Content people write or that
 * Taslim writes for them (briefs, captions, names, emails) is never translated.
 */

export const AR = {
  "Choose file": "اختر ملفاً",
  "Super admin": "المشرف العام",
  Admin: "مشرف",
  "Redirect URL": "رابط إعادة التوجيه",
  Copy: "نسخ",
  "No file chosen": "لم يتم اختيار ملف",
  "Menu": "القائمة",
  "Close menu": "إغلاق القائمة",
  "Right to left layout": "تخطيط من اليمين إلى اليسار",
  active: "نشط",
  "no plan": "بدون باقة",
  expired: "منتهي",
  suspended: "موقوف",
  pending: "قيد الانتظار",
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
  "AI credits": "رصيد الذكاء الاصطناعي (AI credits)",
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
  // Remaining client screens (B-20)
  "A photoreal presenter with lip sync.": "مقدّم واقعي مع مزامنة الشفاه.",
  "A presenter (lip-sync)": "مقدّم (مزامنة الشفاه)",
  "A result, a number, or a customer moment": "نتيجة أو رقم أو موقف لعميل",
  "A stylised 3D character with lip sync and gestures.": "شخصية ثلاثية الأبعاد مع مزامنة الشفاه وإيماءات.",
  "AI animated film look: expressive characters, body language, moving camera.": "أسلوب فيلم متحرك بالذكاء الاصطناعي: شخصيات معبّرة وحركة جسد وكاميرا متحركة.",
  "AI generated scenes": "مشاهد مولّدة بالذكاء الاصطناعي",
  "AI video model": "نموذج فيديو بالذكاء الاصطناعي",
  "About Taslim": "عن تسليم",
  "Accept": "قبول",
  "Access requests": "طلبات الوصول",
  "Account Pending Approval:": "الحساب بانتظار الموافقة:",
  "Account changes to approve": "تغييرات الحساب بانتظار الموافقة",
  "Account password": "كلمة مرور الحساب",
  "Account:": "الحساب:",
  "Active Licences": "التراخيص النشطة",
  "Activity": "النشاط",
  "Add account": "إضافة حساب",
  "Add highlight chips": "إضافة شارات مميزة",
  "Administration": "الإدارة",
  "All months": "كل الأشهر",
  "Allow Duet": "السماح بالدويتو",
  "Allow Stitch": "السماح بالدمج",
  "Allow comments": "السماح بالتعليقات",
  "Allow for 24 hours": "السماح لمدة 24 ساعة",
  "Also connect the Page's linked Instagram account for Reels": "اربط أيضاً حساب إنستغرام المرتبط بالصفحة لنشر الريلز",
  "Also make versions for": "اصنع نسخاً أيضاً لـ",
  "Animation style": "نمط الرسوم المتحركة",
  "Approve & publish": "اعتماد ونشر",
  "Approve account": "اعتماد الحساب",
  "Approve again to apply your choices.": "اعتمد مرة أخرى لتطبيق اختياراتك.",
  "Approve change": "اعتماد التغيير",
  "Ask": "اسأل",
  "Ask my admin for more credits": "اطلب رصيداً إضافياً من المسؤول",
  "Asks for": "يطلب",
  "At least 8 characters": "8 أحرف على الأقل",
  "Audience and offer": "الجمهور والعرض",
  "Authoritative": "واثق",
  "Auto (fit the content)": "تلقائي (حسب المحتوى)",
  "Auto (fits the content)": "تلقائي (حسب المحتوى)",
  "Auto (match presenter or content)": "تلقائي (حسب المقدّم أو المحتوى)",
  "Auto (match the voiceover)": "تلقائي (حسب التعليق الصوتي)",
  "Automatic": "تلقائي",
  "Back to log in": "العودة لتسجيل الدخول",
  "Balance": "التوازن",
  "Best": "الأفضل",
  "Billing period": "فترة الفوترة",
  "Blocked wording": "كلمات محظورة",
  "Book a consultation": "احجز استشارة",
  "Brand Colours": "ألوان العلامة",
  "Brand Display Name": "اسم العلامة الظاهر",
  "Brand Kit & Logo": "هوية العلامة والشعار",
  "Budget": "الميزانية",
  "Business type": "نوع النشاط",
  "Calm": "هادئ",
  "Captions, voiceover and subtitles in English and Arabic": "نصوص وتعليق صوتي وترجمة بالعربية والإنجليزية",
  "Center": "الوسط",
  "Change and regenerate": "تغيير وإعادة الإنشاء",
  "Change temporary password": "تغيير كلمة المرور المؤقتة",
  "Character": "الشخصية",
  "Check again": "تحقق مرة أخرى",
  "Choose a new password.": "اختر كلمة مرور جديدة.",
  "Choose a plan": "اختر باقة",
  "Choose your Facebook Page": "اختر صفحتك على فيسبوك",
  "Choose your LinkedIn Page": "اختر صفحتك على لينكدإن",
  "Choose your plan": "اختر باقتك",
  "Cinematic": "سينمائي",
  "Cinematic scenes + narrator": "مشاهد سينمائية مع راوٍ",
  "Classic character": "شخصية كلاسيكية",
  "Client": "العميل",
  "Code": "الرمز",
  "Comma separated, e.g. guaranteed, cheapest, best in Saudi": "افصل بفواصل، مثل: مضمون، الأرخص، الأفضل في السعودية",
  "Commercial 3D": "إعلان ثلاثي الأبعاد",
  "Company": "شركة",
  "Company Logo": "شعار الشركة",
  "Company Name": "اسم الشركة",
  "Company Website": "موقع الشركة",
  "Company page (needs organization access)": "صفحة الشركة (تحتاج صلاحية المؤسسة)",
  "Complete your Brand Kit:": "أكمل هوية علامتك:",
  "Confirm it's you.": "أكّد هويتك.",
  "Connect LinkedIn": "ربط لينكدإن",
  "Connect a social account": "ربط حساب تواصل",
  "Connect it": "اربطه",
  "Connect the right account": "اربط الحساب الصحيح",
  "Connect this Page": "ربط هذه الصفحة",
  "Connected accounts": "الحسابات المتصلة",
  "Contact Email / Phone": "البريد أو الهاتف للتواصل",
  "Contact Number (WhatsApp)": "رقم التواصل (واتساب)",
  "Continue to Step 2 →": "المتابعة للخطوة 2 ←",
  "Copy": "نسخ",
  "Copy all": "نسخ الكل",
  "Country (Name or Code)": "الدولة (الاسم أو الرمز)",
  "Create": "إنشاء",
  "Create account": "إنشاء حساب",
  "Create your first post": "أنشئ منشورك الأول",
  "Created": "تاريخ الإنشاء",
  "Created content that went live": "محتوى أُنشئ ونُشر",
  "Credentials / Proof": "الاعتمادات / الدليل",
  "Current code or backup code": "الرمز الحالي أو رمز احتياطي",
  "Current colours:": "الألوان الحالية:",
  "Current temporary password": "كلمة المرور المؤقتة الحالية",
  "Custom (5 to 60 seconds)": "مخصص (5 إلى 60 ثانية)",
  "Custom length in seconds": "مدة مخصصة بالثواني",
  "Days left": "الأيام المتبقية",
  "Decline": "رفض",
  "Default CTA": "دعوة الإجراء الافتراضية (CTA)",
  "Delete photo": "حذف الصورة",
  "Delete video": "حذف الفيديو",
  "Deny": "رفض",
  "Did you post it? Tip: download your media first, then attach it in the post composer.": "هل نشرته؟ نصيحة: نزّل الملف أولاً ثم أرفقه في محرر المنشور.",
  "Dismiss": "إغلاق",
  "Done — Back to Log in": "تم: العودة لتسجيل الدخول",
  "Each channel has its own opening and format; the facts should be the same in all.": "لكل قناة افتتاحيتها وتنسيقها، والحقائق نفسها في الجميع.",
  "Each scene opens with your clip, then a matching stock shot.": "يبدأ كل مشهد بمقطعك ثم لقطة مخزون مناسبة.",
  "Edit this version": "تعديل هذه النسخة",
  "Email": "البريد الإلكتروني",
  "Email OTP": "رمز التحقق عبر البريد (OTP)",
  "Ends": "ينتهي",
  "Energetic": "حيوي",
  "Engine": "المحرك",
  "Enter a setup key": "أدخل مفتاح الإعداد",
  "Enter and confirm your new password below.": "أدخل كلمة المرور الجديدة وأكدها أدناه.",
  "Every channel": "كل القنوات",
  "Every scene created by an AI video model. Uses credits.": "كل مشهد يُنشأ بنموذج فيديو ذكي. يستخدم الرصيد.",
  "Every shot comes from your own videos, in the order below.": "كل لقطة من فيديوهاتك، بالترتيب أدناه.",
  "Experienced executive (40 to 50)": "تنفيذي متمرس (40 إلى 50)",
  "Facebook Pages": "صفحات فيسبوك",
  "Facts in this version": "الحقائق في هذه النسخة",
  "Fastest": "الأسرع",
  "Filter by month": "تصفية حسب الشهر",
  "Filter by status": "تصفية حسب الحالة",
  "Filter media by type": "تصفية حسب النوع",
  "Fix the item marked as required, then choose Check again.": "أصلح البند المطلوب ثم اختر تحقق مرة أخرى.",
  "Footage": "اللقطات",
  "Footage source": "مصدر اللقطات",
  "Footage type": "نوع اللقطات",
  "Forgot password": "نسيت كلمة المرور",
  "Friendly": "ودود",
  "From": "من",
  "From date": "من تاريخ",
  "Full Name": "الاسم الكامل",
  "Get back into your workspace.": "عد إلى مساحة عملك.",
  "Give credits": "منح رصيد",
  "Glass Promo": "إعلان زجاجي",
  "Goal": "الهدف",
  "Goes to:": "يُنشر إلى:",
  "History": "السجل",
  "How Taslim works": "كيف يعمل تسليم",
  "I approve the credits for this video.": "أوافق على رصيد هذا الفيديو.",
  "Image or video": "صورة أو فيديو",
  "Image post": "منشور صورة",
  "Images and videos made": "الصور والفيديوهات المنشأة",
  "Inbox & Approvals": "الوارد والموافقات",
  "Inbox & approvals": "الوارد والموافقات",
  "Individual": "فرد",
  "Industry / What You Do": "المجال / ماذا تقدم",
  "Inspiring": "ملهم",
  "Landscape (16:9)": "أفقي (16:9)",
  "Languages you publish in": "لغات النشر",
  "Last Month": "الشهر الماضي",
  "Let AI decide": "دع الذكاء الاصطناعي يقرر",
  "License": "الترخيص",
  "LinkedIn Pages": "صفحات لينكدإن",
  "LinkedIn isn't connected.": "لينكدإن غير متصل.",
  "Lip sync and small gestures.": "مزامنة الشفاه وإيماءات بسيطة.",
  "Loading brand settings…": "جارٍ تحميل إعدادات العلامة…",
  "Loading dashboard…": "جارٍ تحميل لوحة التحكم…",
  "Loading page...": "جارٍ تحميل الصفحة...",
  "Loading social accounts…": "جارٍ تحميل حسابات التواصل…",
  "Loading studio…": "جارٍ تحميل الاستوديو…",
  "Loading…": "جارٍ التحميل…",
  "Low-cost test draft": "مسودة تجريبية منخفضة التكلفة",
  "Mark all as read": "تعليم الكل كمقروء",
  "Marketing objective": "الهدف التسويقي",
  "Modern 3D animation": "رسوم ثلاثية الأبعاد حديثة",
  "Monthly Uploads Graph": "رسم المنشورات الشهري",
  "More styles (Glass promo, Commercial 3D)": "أنماط أخرى (إعلان زجاجي، إعلان ثلاثي الأبعاد)",
  "Most realistic face and lips.": "أكثر وجه وشفاه واقعية.",
  "Mostly helpful posts": "منشورات مفيدة غالباً",
  "Mostly offers": "عروض غالباً",
  "Music Usage Confirmation": "تأكيد استخدام الموسيقى",
  "Music volume": "مستوى الموسيقى",
  "My clips + stock": "مقاطعي + مخزون",
  "Names or hex codes, separated by commas": "أسماء أو رموز ألوان مفصولة بفواصل",
  "Natural body language, moving background.": "لغة جسد طبيعية وخلفية متحركة.",
  "Never used in any post or video": "لا تُستخدم في أي منشور أو فيديو",
  "New password (min 8 characters)": "كلمة مرور جديدة (8 أحرف على الأقل)",
  "No changes recorded yet.": "لا تغييرات مسجلة بعد.",
  "No notifications yet.": "لا إشعارات بعد.",
  "No saved offer or approved fact behind this topic.": "لا يوجد عرض محفوظ أو حقيقة معتمدة لهذا الموضوع.",
  "None": "لا شيء",
  "Not available on this server yet.": "غير متاح على هذا الخادم بعد.",
  "Not needed here": "غير مطلوب هنا",
  "Not yet": "ليس بعد",
  "Note (optional)": "ملاحظة (اختياري)",
  "Note for the team (optional)": "ملاحظة للفريق (اختياري)",
  "Nothing is published or charged until you approve it": "لا يُنشر شيء ولا يُخصم رصيد حتى توافق",
  "Off (no subtitles)": "إيقاف (بدون ترجمة)",
  "Offers and helpful posts": "عروض ومنشورات مفيدة",
  "Official API": "الواجهة الرسمية",
  "Official X API": "واجهة إكس الرسمية",
  "On-brand posts and videos, ready when your team is.": "منشورات وفيديوهات بهوية علامتك، جاهزة متى احتاجها فريقك.",
  "On-screen text": "النص على الشاشة",
  "Onboarding Assistant": "مساعد البداية",
  "One brief, a version for each channel with the same facts.": "وصف واحد، ونسخة لكل قناة بالحقائق نفسها.",
  "One per line: credentials, results or proof the business has approved": "سطر لكل بند: اعتمادات أو نتائج أو أدلة اعتمدتها الشركة",
  "Only my clips": "مقاطعي فقط",
  "Open": "فتح",
  "Opening…": "جارٍ الفتح…",
  "Optional: paste post URL": "اختياري: الصق رابط المنشور",
  "PNG, JPG, or WEBP (max 5 MB)": "PNG أو JPG أو WEBP (حتى 5 ميغابايت)",
  "Password & security": "كلمة المرور والأمان",
  "Peak Month": "أعلى شهر",
  "Pending Approvals": "موافقات معلقة",
  "People in scenes (lip-sync)": "أشخاص في المشاهد (مزامنة الشفاه)",
  "People speak on camera with lip sync.": "أشخاص يتحدثون أمام الكاميرا مع مزامنة الشفاه.",
  "Performance: loading…": "الأداء: جارٍ التحميل…",
  "Period": "الفترة",
  "Personal / Portfolio Website": "الموقع الشخصي",
  "Personal or Brand Logo": "الشعار الشخصي أو شعار العلامة",
  "Photo": "صورة",
  "Plan & license": "الباقة والترخيص",
  "Platform Uploads Graph": "رسم المنشورات حسب المنصة",
  "Platforms": "المنصات",
  "Portrait (9:16)": "عمودي (9:16)",
  "Post format": "تنسيق المنشور",
  "Post on LinkedIn as": "النشر على لينكدإن باسم",
  "Posts live on your channels": "منشورات منشورة على قنواتك",
  "Posts per week": "منشورات في الأسبوع",
  "Premium": "مميز",
  "Prepared by": "أعده",
  "Preview on Dark": "معاينة على خلفية داكنة",
  "Preview on Light": "معاينة على خلفية فاتحة",
  "Products or Services / Offer": "المنتجات أو الخدمات / العرض",
  "Products or Services Offered": "المنتجات أو الخدمات المقدمة",
  "Profession or Industry": "المهنة أو المجال",
  "Professional": "احترافي",
  "Profile & Brand:": "الملف والعلامة:",
  "Proof": "الدليل",
  "Publish rate": "نسبة النشر",
  "Published to": "نُشر على",
  "Publishing…": "جارٍ النشر…",
  "Quality and credits": "الجودة والرصيد",
  "Ready in about a minute.": "جاهز خلال دقيقة تقريباً.",
  "Real person": "شخص حقيقي",
  "Real stock video picked for your business.": "فيديو مخزون حقيقي مختار لنشاطك.",
  "Realistic people in motion with a voiceover, no lip sync.": "أشخاص واقعيون يتحركون مع تعليق صوتي، بدون مزامنة شفاه.",
  "Recent decisions": "القرارات الأخيرة",
  "Recommended": "موصى به",
  "Register once. Verified, approved, and ready to publish.": "سجّل مرة واحدة. تحقق واعتماد وجاهزية للنشر.",
  "Registered name · contact us to change it": "الاسم المسجل · تواصل معنا لتغييره",
  "Reject": "رفض",
  "Renew plan": "تجديد الباقة",
  "Renew same plan": "تجديد الباقة نفسها",
  "Replace": "استبدال",
  "Request a new reset link": "اطلب رابط استعادة جديداً",
  "Request changes": "طلب تعديلات",
  "Request changes instead": "اطلب تعديلات بدلاً من ذلك",
  "Requested": "مطلوب",
  "Requested:": "المطلوب:",
  "Reset password": "إعادة تعيين كلمة المرور",
  "Review cost and generate": "راجع التكلفة وأنشئ",
  "Same brief and facts for another channel (each version is written for that channel):": "الوصف والحقائق نفسها لقناة أخرى (كل نسخة تُكتب لقناتها):",
  "Saudi professional man (thobe & shemagh)": "رجل سعودي محترف (ثوب وشماغ)",
  "Saudi professional woman (abaya & hijab)": "امرأة سعودية محترفة (عباية وحجاب)",
  "Save these backup codes now. Each works once if you lose your phone.": "احفظ رموز الاحتياط الآن. كل رمز يعمل مرة واحدة إذا فقدت هاتفك.",
  "Save your backup codes": "احفظ رموز الاحتياط",
  "Saving…": "جارٍ الحفظ…",
  "Script, scenes, voiceover, subtitles and music, cut to the platform's format.": "نص ومشاهد وتعليق صوتي وترجمة وموسيقى بتنسيق المنصة.",
  "Search caption or title...": "ابحث في النص أو العنوان...",
  "Security (2FA)": "الأمان (التحقق بخطوتين 2FA)",
  "Select month range": "اختر نطاق الأشهر",
  "Send request": "إرسال الطلب",
  "Senior leader (55 to 65)": "قائد خبير (55 إلى 65)",
  "Set up": "إعداد",
  "Settings": "الإعدادات",
  "Setup key:": "مفتاح الإعداد:",
  "Sign in to LinkedIn, Instagram, Facebook, TikTok or X once. We never see your password.": "سجّل الدخول إلى لينكدإن أو إنستغرام أو فيسبوك أو تيك توك أو إكس مرة واحدة. لا نرى كلمة مرورك أبداً.",
  "Social platforms": "منصات التواصل",
  "Some checks need attention. You can still approve, but fix them for the best result.": "بعض الفحوصات تحتاج انتباهاً. يمكنك الاعتماد، لكن أصلحها لأفضل نتيجة.",
  "Spoken words": "الكلمات المنطوقة",
  "Square (1:1)": "مربع (1:1)",
  "Stock and your clips": "مخزون ومقاطعك",
  "Stock footage": "لقطات مخزون",
  "Storyboard": "لوحة القصة (Storyboard)",
  "Storyboard: approve the story before it renders": "لوحة القصة: اعتمد القصة قبل إنشاء الفيديو",
  "Subtitle position": "موضع الترجمة",
  "Subtitle size": "حجم الترجمة",
  "Takes effect immediately.": "يسري فوراً.",
  "Target Audience": "الجمهور المستهدف",
  "Taslim": "تسليم",
  "Tell us about your business": "أخبرنا عن نشاطك",
  "Test mode is on.": "وضع الاختبار مفعّل.",
  "Text on the picture. Changing it keeps the same picture and uses no image allowance.": "نص على الصورة. تغييره يبقي الصورة نفسها ولا يستهلك رصيد الصور.",
  "The tone of every caption and the colours used in images and video graphics.": "نبرة كل نص والألوان المستخدمة في الصور ورسومات الفيديو.",
  "This Month": "هذا الشهر",
  "This account does not look like your business. Disconnect it and connect the right one.": "هذا الحساب لا يبدو لنشاطك. افصله واربط الحساب الصحيح.",
  "This account is correct, approve": "هذا الحساب صحيح، اعتمد",
  "This video doesn't use paid AI credits, so no approval is needed.": "هذا الفيديو لا يستخدم رصيداً مدفوعاً، فلا حاجة للموافقة.",
  "Tier": "الفئة",
  "To": "إلى",
  "To change a saved price, edit it in Settings › Services, offers and approved facts.": "لتغيير سعر محفوظ، عدّله في الإعدادات › الخدمات والعروض والحقائق المعتمدة.",
  "To date": "إلى تاريخ",
  "Tone of Voice": "نبرة الصوت",
  "Try again": "حاول مرة أخرى",
  "Turn off": "إيقاف",
  "Turn on": "تشغيل",
  "Two-step verification": "التحقق بخطوتين",
  "Type an idea (or leave it blank) and Taslim writes the caption and designs the image.": "اكتب فكرة (أو اتركها فارغة) وسيكتب تسليم النص ويصمم الصورة.",
  "Upload at least one clip, or stock footage will be used instead.": "ارفع مقطعاً واحداً على الأقل، وإلا ستُستخدم لقطات المخزون.",
  "Upload your company logo and default CTA so every video and post uses your own brand.": "ارفع شعار شركتك ودعوة الإجراء الافتراضية ليحمل كل فيديو ومنشور علامتك.",
  "Use a different account": "استخدم حساباً آخر",
  "Used for video watermarks, end cards, and social captions.": "يُستخدم في علامة الفيديو وبطاقات النهاية ونصوص التواصل.",
  "Username": "اسم المستخدم",
  "Verify Account:": "تحقق من الحساب:",
  "Verify and turn on": "تحقق وفعّل",
  "Verify via OTP": "تحقق عبر رمز",
  "Verifying reset link…": "جارٍ التحقق من الرابط…",
  "Video post": "منشور فيديو",
  "Video preview": "معاينة الفيديو",
  "Videos are made from free sample footage, and no AI credits are charged.": "الفيديوهات تُصنع من لقطات مجانية، ولا يُخصم رصيد ذكاء اصطناعي.",
  "Voice age": "عمر الصوت",
  "Voice and look": "الصوت والمظهر",
  "Voice details (optional: gender, age, personality)": "تفاصيل الصوت (اختياري: الجنس والعمر والشخصية)",
  "Voice gender": "جنس الصوت",
  "Voice personality": "شخصية الصوت",
  "Voice, subtitles and music (optional: chosen for you from the language)": "الصوت والترجمة والموسيقى (اختياري: تُختار تلقائياً حسب اللغة)",
  "Voiceover is unavailable right now. Videos will still have subtitles and music.": "التعليق الصوتي غير متاح حالياً. ستبقى الترجمة والموسيقى في الفيديو.",
  "Warm": "دافئ",
  "Watch": "مشاهدة",
  "Watch the video": "شاهد الفيديو",
  "We'll create a reset link for your registered work email.": "سننشئ رابط استعادة لبريد العمل المسجل.",
  "What for? (optional)": "لماذا؟ (اختياري)",
  "What should change?": "ما الذي يجب تغييره؟",
  "What you do, who you serve and your offer. Every caption is written from this.": "ماذا تقدم ومن تخدم وما عرضك. كل نص يُكتب من هذا.",
  "WhatsApp OTP": "رمز التحقق عبر واتساب (OTP)",
  "Who can watch this video": "من يمكنه مشاهدة الفيديو",
  "Who speaks in the video?": "من يتحدث في الفيديو؟",
  "Who the content is written for, and what it should lead them to.": "لمن يُكتب المحتوى، وإلى ماذا يقودهم.",
  "Work email": "بريد العمل",
  "Write it again": "اكتبه مرة أخرى",
  "Yes, mark published": "نعم، علّمه كمنشور",
  "You changed the words. Approving checks them again first.": "غيّرت الكلمات. سيُعاد فحصها قبل الاعتماد.",
  "You're all caught up. Nothing is waiting for your approval.": "لا جديد. لا شيء بانتظار موافقتك.",
  "Young professional (25 to 35)": "محترف شاب (25 إلى 35)",
  "Your account and plan are activated after our team approves them.": "يُفعَّل حسابك وباقتك بعد موافقة فريقنا.",
  "Your clips when you have some, mixed with matching stock footage.": "مقاطعك إن وُجدت، مع لقطات مخزون مناسبة.",
  "Your company profile, brand, plan and sign-in security.": "ملف شركتك وعلامتك وباقتك وأمان الدخول.",
  "Your post preview appears here after you choose Generate post.": "تظهر معاينة منشورك هنا بعد اختيار إنشاء المنشور.",
  "Run a connection test": "اختبار الاتصال",
  "Testing…": "جارٍ الاختبار…",
  "Writing…": "جارٍ الكتابة…",
  "Approve storyboard and make the video": "اعتمد لوحة القصة واصنع الفيديو",
  "Write the storyboard": "اكتب لوحة القصة",
  "Write the storyboard again": "اكتب لوحة القصة مرة أخرى",
  "Checking…": "جارٍ الفحص…",
  "Starting…": "جارٍ البدء…",
  "Opening": "افتتاحية",
  "Scene": "مشهد",
  "Call to action": "دعوة للإجراء",
  "Done": "تم",
  "Edit": "تعديل",
  "Gender": "الجنس",
};

const SKIP = new Set(["TEXTAREA", "INPUT", "SCRIPT", "STYLE", "CODE", "PRE", "SVG"]);
const CACHE_KEY = "taslim_ar_cache_v2";
const ORIGINAL = new WeakMap(); // text node -> its English text, so React updates and late translations work
const ATTRS = ["placeholder", "title", "aria-label"];
let cache = {};
let pending = new Map(); // template -> Set of nodes/attribute targets waiting for it
let timer = null;

export function getUiLanguage() {
  try {
    return localStorage.getItem("taslim_ui_lang") === "ar" ? "ar" : "en";
  } catch {
    return "en";
  }
}

export function getUiDirection() {
  try {
    return localStorage.getItem("taslim_ui_dir") === "rtl" ? "rtl" : "ltr";
  } catch {
    return "ltr";
  }
}

export function setUiDirection(dir) {
  try {
    localStorage.setItem("taslim_ui_dir", dir === "rtl" ? "rtl" : "ltr");
  } catch {
    // storage unavailable
  }
  window.location.reload();
}

export function setUiLanguage(lang) {
  try {
    localStorage.setItem("taslim_ui_lang", lang === "ar" ? "ar" : "en");
  } catch {
    // storage unavailable: the choice lasts for this page only
  }
  window.location.reload();
}

// "Version 3 of 7" -> template "Version {0} of {1}" + ["3", "7"], so one translation serves every number.
function toTemplate(text) {
  const nums = [];
  const tpl = text.replace(/\d[\d,.:]*/g, (m) => `{${nums.push(m) - 1}}`);
  return { tpl, nums };
}

function fromTemplate(ar, nums) {
  return ar.replace(/\{(\d+)\}/g, (m, i) => (nums[Number(i)] !== undefined ? nums[Number(i)] : m));
}

function wanted(text) {
  return text.length <= 400 && /[A-Za-z]{2,}/.test(text) && !/@/.test(text) && !/^(https?:\/\/|www\.)/i.test(text);
}

// Arabic for one interface string, or null (and queue it for the server).
function lookup(raw, target) {
  const key = raw.trim();
  if (!key) return null;
  if (AR[key]) return raw.replace(key, AR[key]);
  const m = key.match(/^(.*?)([:.…?!]*)$/);
  const core = m ? m[1].trim() : key;
  const tail = m ? m[2] : "";
  if (core && AR[core]) return raw.replace(key, AR[core] + tail);
  if (!wanted(key)) return null;
  const { tpl, nums } = toTemplate(key);
  if (cache[tpl]) return raw.replace(key, fromTemplate(cache[tpl], nums));
  if (target) {
    if (!pending.has(tpl)) pending.set(tpl, new Set());
    pending.get(tpl).add(target);
    schedule();
  }
  return null;
}

function schedule() {
  if (timer) return;
  timer = setTimeout(flush, 350);
}

async function flush() {
  timer = null;
  const batch = [...pending.keys()].slice(0, 60);
  if (!batch.length) return;
  const targets = batch.map((t) => [t, pending.get(t)]);
  batch.forEach((t) => pending.delete(t));
  try {
    const resp = await fetch("/api/i18n/ar", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ texts: batch }),
    });
    const data = await resp.json();
    const got = (data && data.t) || {};
    for (const [k, v] of Object.entries(got)) cache[k] = clean(v);
    try {
      localStorage.setItem(CACHE_KEY, JSON.stringify(cache));
    } catch {
      // full storage: translations still apply for this visit
    }
    for (const [, set] of targets) set.forEach(applyTarget);
  } catch {
    // server unreachable: the English stays
  }
  if (pending.size) schedule();
}

function applyTarget(target) {
  if (target.node) translateText(target.node);
  else if (target.el) translateAttrs(target.el);
}

const BRANDS = "(?:LinkedIn|Facebook|Instagram|TikTok|X|WhatsApp|Taslim|Meta|Twitter|YouTube|Google)";
const BRAND_RE = new RegExp(`\\s*\\(\\s*${BRANDS}(?:\\s+${BRANDS})*\\s*\\)`, "g");

function clean(ar) {
  return String(ar || "")
    .replace(BRAND_RE, "")
    .replace(/\(\(([^()]*)\)\)/g, "($1)")
    .replace(/(\([^()]+\))\s*\1/g, "$1")
    .replace(/[ \t]{2,}/g, " ");
}

// Emails and links keep their own left-to-right order inside Arabic sentences.
const LTR_RUN = /([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|https?:\/\/\S+|www\.\S+)/g;
function isolateLtr(text) {
  return text.replace(LTR_RUN, (m) => (m.startsWith("\u2066") ? m : `\u2066${m}\u2069`));
}

// Dates and times shown in Arabic (Gregorian calendar, Latin digits so numbers stay easy to check).
function patchDates() {
  const AR_LOCALE = "ar-SA-u-ca-gregory-nu-latn";
  const pick = (loc) => (!loc || /^en/i.test(String(loc)) ? AR_LOCALE : loc);
  for (const name of ["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]) {
    const orig = Date.prototype[name];
    Date.prototype[name] = function (loc, opts) {
      return orig.call(this, pick(loc), opts);
    };
  }
  const DTF = Intl.DateTimeFormat;
  Intl.DateTimeFormat = function (loc, opts) {
    return new DTF(pick(loc), opts);
  };
  Intl.DateTimeFormat.prototype = DTF.prototype;
  Intl.DateTimeFormat.supportedLocalesOf = DTF.supportedLocalesOf;
}

function blocked(el) {
  return !el || SKIP.has(el.tagName) || el.closest("[data-no-translate],[contenteditable],[dir='auto']");
}

function translateText(node) {
  const parent = node.parentElement;
  if (blocked(parent)) return;
  const current = node.nodeValue;
  let original = ORIGINAL.get(node);
  // React replaced the text, or this is the first visit: remember the English.
  if (original === undefined || (current !== original.ar && current !== original.en)) {
    original = { en: current, ar: null };
    ORIGINAL.set(node, original);
  }
  const found = lookup(original.en, { node });
  const ar = found ? isolateLtr(found) : LTR_RUN.test(current) && /[\u0600-\u06FF]/.test(parent.textContent) ? isolateLtr(current) : null;
  LTR_RUN.lastIndex = 0;
  if (ar && ar !== current) {
    original.ar = ar;
    node.nodeValue = ar;
    parent.setAttribute("data-ar", "");
  }
}

function translateAttrs(el) {
  if (el.closest("[data-no-translate]")) return;
  for (const attr of ATTRS) {
    const v = el.getAttribute(attr);
    if (!v) continue;
    const en = el.getAttribute(`data-en-${attr}`) || v;
    const ar = lookup(en, { el });
    if (ar && ar !== v) {
      el.setAttribute(`data-en-${attr}`, en);
      el.setAttribute(attr, ar);
    }
  }
}

function walk(root) {
  if (root.nodeType === Node.TEXT_NODE) {
    translateText(root);
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  translateAttrs(root);
  if (SKIP.has(root.tagName) || root.matches?.("[data-no-translate],[dir='auto']")) return;
  if (root.tagName === "SELECT") {
    root.querySelectorAll("option").forEach((o) => o.childNodes.forEach(walk));
    return;
  }
  root.childNodes.forEach(walk);
}

/** Start the Arabic interface when chosen. The layout is not changed; only the words are. */
export function startArabicInterface() {
  if (getUiLanguage() !== "ar") return () => {};
  try {
    cache = JSON.parse(localStorage.getItem(CACHE_KEY) || "{}") || {};
  } catch {
    cache = {};
  }
  for (const k of Object.keys(cache)) cache[k] = clean(cache[k]);
  if (getUiDirection() === "rtl") {
    document.documentElement.setAttribute("dir", "rtl");
  }
  document.documentElement.setAttribute("lang", "ar");
  patchDates();
  walk(document.body);
  // Everything already translated on the server, so pages open in Arabic without waiting.
  fetch("/api/i18n/ar", { credentials: "same-origin" })
    .then((r) => r.json())
    .then((data) => {
      for (const [k, v] of Object.entries((data && data.t) || {})) cache[k] = clean(v);
      try {
        localStorage.setItem(CACHE_KEY, JSON.stringify(cache));
      } catch {
        // full storage
      }
      walk(document.body);
    })
    .catch(() => {});
  const obs = new MutationObserver((list) => {
    for (const m of list) {
      if (m.type === "characterData") translateText(m.target);
      else if (m.type === "attributes") translateAttrs(m.target);
      else m.addedNodes.forEach(walk);
    }
  });
  obs.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  return () => obs.disconnect();
}
