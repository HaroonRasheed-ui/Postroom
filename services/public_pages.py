"""Public pages every client can open without signing in: terms, privacy, help and support, in English and Arabic.

The wording is a plain-language starting point written for the pilot. Have it reviewed by a lawyer before a
paid launch (the reviewer's recommendation), then edit the text here. The support contact comes from
SUPPORT_EMAIL (and SUPPORT_WHATSAPP if set) in .env.
"""

from __future__ import annotations

import html
import os

PRODUCT = os.getenv("PRODUCT_NAME", "Taslim").strip() or "Taslim"


def _contact() -> tuple[str, str]:
    email = os.getenv("SUPPORT_EMAIL", "").strip() or os.getenv("SMTP_FROM", "").strip()
    wa = os.getenv("SUPPORT_WHATSAPP", "").strip()
    return email, wa


def _sections(page: str) -> tuple[str, list[tuple[str, str]], str, list[tuple[str, str]]]:
    email, wa = _contact()
    contact_en = (f"Email: {email}" if email else "Email: ask your account manager") + (f" | WhatsApp: {wa}" if wa else "")
    contact_ar = (f"البريد الإلكتروني: {email}" if email else "البريد الإلكتروني: تواصل مع مدير حسابك") + (
        f" | واتساب: {wa}" if wa else "")
    if page == "terms":
        return (
            "Terms of use",
            [
                ("The service", (f"{PRODUCT} helps a business write social media posts, make pictures and short videos "
                 "from its own profile and briefs, and publish them to accounts the business connects.")),
                ("Your content and approval", ("You stay responsible for what is published. Every post and video is a "
                 "draft until a person in your business approves it. Check prices, dates and claims before approving.")),
                ("Your accounts", ("Connect only social accounts you own or are allowed to manage. We use the official "
                 "connection of each platform and never ask for your social media passwords.")),
                ("Fair use", ("Do not use the service for unlawful, misleading or harmful content, or to copy other "
                 "people's work.")),
                ("Plans and credits", ("Your plan, its credits and its end date are shown in Settings. AI options that "
                 "use credits say so before you start them.")),
                ("Changes", "We may update these terms; the date below shows the latest version."),
            ],
            "شروط الاستخدام",
            [
                ("الخدمة", (f"تساعد {PRODUCT} المنشآت على كتابة منشورات التواصل الاجتماعي وإنشاء الصور ومقاطع الفيديو "
                 "القصيرة من ملفها التعريفي وموجزاتها، ونشرها على الحسابات التي تربطها المنشأة.")),
                ("المحتوى والموافقة", ("أنت مسؤول عما يُنشر. كل منشور أو فيديو يبقى مسودة حتى يوافق عليه شخص من "
                 "منشأتك. راجع الأسعار والتواريخ والادعاءات قبل الموافقة.")),
                ("الحسابات", ("اربط فقط الحسابات التي تملكها أو المخوّل بإدارتها. نستخدم الربط الرسمي لكل منصة "
                 "ولا نطلب كلمات مرور حساباتك.")),
                ("الاستخدام المقبول", "لا تستخدم الخدمة لمحتوى مخالف للنظام أو مضلل أو ضار أو منسوخ من الآخرين."),
                ("الباقات والرصيد", ("تظهر باقتك ورصيدك وتاريخ انتهائها في الإعدادات، وتوضح الخيارات التي تستهلك "
                 "الرصيد ذلك قبل البدء.")),
                ("التعديلات", "قد نحدّث هذه الشروط، ويوضح التاريخ أدناه آخر نسخة."),
            ],
        )
    if page == "privacy":
        return (
            "Privacy notice",
            [
                ("What we keep", ("Your business profile, logo and brand settings, the briefs you write, the posts, "
                 "pictures and videos made for you, publishing results, and the names and emails of your users.")),
                ("Why", ("Only to make, store and publish your content, to run your plan and credits, and to keep the "
                 "service secure.")),
                ("AI and hosting providers", ("To write and make content we send the brief and your profile text to AI "
                 "providers, and search words to stock footage services. They process it only to answer the request: "
                 "Google Gemini (writing; Google global infrastructure), OpenAI (pictures; USA), fal.ai (motion, AI "
                 "video and voice; USA), Cloudflare, Pollinations and Hugging Face (free pictures; global), Pexels "
                 "and Pixabay (stock video search; global). Approved posts go to the social platforms you connect. "
                 "The database and your files are kept on our own server.")),
                ("How long", ("Finished posts and videos are kept for 12 months unless you delete them earlier. "
                 "Connection tokens are deleted when you disconnect an account.")),
                ("Marketing", "We do not sell your data or use it to advertise to you."),
                ("Your rights", "Ask us to see, correct, export or delete your data using the contact below."),
            ],
            "إشعار الخصوصية",
            [
                ("ما نحتفظ به", ("ملف منشأتك وشعارها وإعدادات الهوية، والموجزات التي تكتبها، والمنشورات والصور "
                 "والفيديوهات المنشأة لك، ونتائج النشر، وأسماء مستخدميك وبريدهم الإلكتروني.")),
                ("لماذا", "فقط لإنشاء محتواك وحفظه ونشره، وتشغيل باقتك ورصيدك، وحماية الخدمة."),
                ("مزودو الذكاء الاصطناعي والاستضافة", ("لإنشاء المحتوى نرسل الموجز ونص ملفك إلى مزودي ذكاء اصطناعي، "
                 "وكلمات البحث إلى خدمات اللقطات، ويعالجونها لتنفيذ الطلب فقط: Google Gemini (الكتابة؛ بنية Google "
                 "العالمية)، OpenAI (الصور؛ الولايات المتحدة)، fal.ai (الحركة والفيديو والصوت؛ الولايات المتحدة)، "
                 "Cloudflare وPollinations وHugging Face (صور مجانية؛ عالمي)، Pexels وPixabay (بحث اللقطات؛ عالمي). "
                 "المنشورات المعتمدة تُرسل إلى المنصات التي تربطها، وقاعدة البيانات وملفاتك محفوظة على خادمنا.")),
                ("مدة الحفظ", ("تُحفظ المنشورات والفيديوهات النهائية 12 شهرًا ما لم تحذفها قبل ذلك، وتُحذف بيانات "
                 "الربط عند فصل الحساب.")),
                ("التسويق", "لا نبيع بياناتك ولا نستخدمها للإعلان لك."),
                ("حقوقك", "اطلب الاطلاع على بياناتك أو تصحيحها أو تصديرها أو حذفها عبر وسيلة التواصل أدناه."),
            ],
        )
    if page == "help":
        return (
            "Help",
            [
                ("1. Set up your profile", ("Settings: describe the business, audience, offer and voice, and upload "
                 "your logo. Every post and video is written from it.")),
                ("2. Make an image post", ("Create content: choose the channel, write the offer with its price, date "
                 "and call to action, choose the language, then Generate.")),
                ("3. Check and approve", ("Read the caption and the facts note under it, edit if needed, then Approve. "
                 "Nothing is published without approval.")),
                ("4. Make a video", ("Video post: write the idea or the exact voiceover, choose style, length and "
                 "format, then Create. A free 20 second video takes about 2 to 3 minutes.")),
                ("5. Publish or download", "Publish to a connected account, or download and post it yourself."),
            ],
            "المساعدة",
            [
                ("١. أكمل ملف المنشأة", "الإعدادات: صف نشاطك وجمهورك وعرضك وأسلوبك وارفع شعارك، فكل محتوى يُكتب منه."),
                ("٢. أنشئ منشور صورة", ("إنشاء محتوى: اختر المنصة، واكتب العرض مع السعر والتاريخ والدعوة لاتخاذ "
                 "إجراء، واختر اللغة ثم إنشاء.")),
                ("٣. راجع ووافق", "اقرأ النص وملاحظة الحقائق أسفله، وعدّل عند الحاجة ثم وافق. لا يُنشر شيء دون موافقة."),
                ("٤. أنشئ فيديو", "منشور فيديو: اكتب الفكرة أو نص التعليق الصوتي، واختر النمط والمدة والمقاس ثم إنشاء."),
                ("٥. انشر أو نزّل", "انشر على حساب مربوط، أو نزّل الملف وانشره بنفسك."),
            ],
        )
    return (
        "Support",
        [
            ("Contact", contact_en),
            ("Hours", "Sunday to Thursday, 9:00 to 18:00 Riyadh time."),
            ("What to send", ("Your workspace name, what you were doing, and a screenshot. For a video, its number "
             "(for example Video #128).")),
        ],
        "الدعم",
        [
            ("التواصل", contact_ar),
            ("الأوقات", "من الأحد إلى الخميس، 9:00 إلى 18:00 بتوقيت الرياض."),
            ("ماذا ترسل", "اسم مساحة العمل، وما كنت تفعله، ولقطة شاشة. وللفيديو رقمه (مثل Video #128)."),
        ],
    )


def render(page: str) -> str:
    title_en, en, title_ar, ar = _sections(page)
    nav = " · ".join(f'<a href="/{p}">{t}</a>' for p, t in
                     (("help", "Help"), ("support", "Support"), ("terms", "Terms"), ("privacy", "Privacy"), ("login", "Sign in")))

    def block(items: list[tuple[str, str]]) -> str:
        return "".join(f"<h3>{html.escape(h)}</h3><p>{html.escape(t)}</p>" for h, t in items)

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title_en)} | {PRODUCT}</title>
<style>
body{{margin:0;font-family:Inter,Segoe UI,Tahoma,Arial,sans-serif;background:#0b1020;color:#e8ecf8}}
.wrap{{max-width:980px;margin:0 auto;padding:32px 20px 60px}}
.top{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}}
.brand{{font-weight:800;font-size:1.3rem}} nav a{{color:#a5b4fc;text-decoration:none}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:28px;margin-top:24px}}
.card{{background:#121a33;border:1px solid #26305a;border-radius:14px;padding:22px}}
h1{{font-size:1.4rem;margin:0 0 6px}} h3{{font-size:1rem;margin:18px 0 6px;color:#fff}}
p{{margin:0;line-height:1.6;color:#c9d1ea}} .ar{{direction:rtl;text-align:right;font-family:Tahoma,Arial,sans-serif}}
.note{{margin-top:22px;color:#8f99bd;font-size:.85rem}}
@media (max-width:760px){{.cols{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
<div class="top"><div class="brand">{PRODUCT}</div><nav>{nav}</nav></div>
<div class="cols"><section class="card"><h1>{html.escape(title_en)}</h1>{block(en)}</section>
<section class="card ar" lang="ar"><h1>{html.escape(title_ar)}</h1>{block(ar)}</section></div>
<p class="note">Last updated: 30 December 2026.</p>
</div></body></html>"""


__all__ = ["render"]
