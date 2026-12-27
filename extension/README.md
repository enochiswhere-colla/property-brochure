# Send page to Brochures — browser extension (Edge / Chrome)

One click on a listing page you opened sends its details **and its real
photos** to the Brochures app running on this computer
(`http://127.0.0.1:8000`). The app tab opens at **Check details**.

Why not just the bookmark? Some photo sites (for example Zameen's photo
CDN) block the bookmark from copying photos, so details arrived with
0 photos. This extension is allowed to fetch the gallery photo files
itself, so the photos come with the details.

## Install (one time)

You need the extension folder. If you received a
`brochure-capture-extension-*.zip` file, right-click it → **Extract
All** first. The folder is named `brochure-capture-extension` (inside
the app's source it is the `extension` folder).

**Microsoft Edge**

1. Open Edge. Type `edge://extensions` in the address bar, press Enter.
2. Turn on **Developer mode** (switch on the left side).
3. Click **Load unpacked**.
4. Choose the `brochure-capture-extension` folder. Click **Select Folder**.
5. Click the puzzle-piece icon in the toolbar, then the pin next to
   **Send page to Brochures** so its button stays visible.

**Google Chrome**

1. Open Chrome. Type `chrome://extensions` in the address bar, press Enter.
2. Turn on **Developer mode** (switch at the top right).
3. Click **Load unpacked**.
4. Choose the `brochure-capture-extension` folder. Click **Select Folder**.
5. Click the puzzle-piece icon, then the pin next to
   **Send page to Brochures**.

Developer mode must stay on — the extension is not in the Edge/Chrome
stores yet, so this is the install route for now.

## Use

1. Open the Brochures app on this computer and keep it open
   (`http://127.0.0.1:8000`). Sign in there if it asks.
2. Open the listing page in Edge/Chrome.
3. Click the **Send page to Brochures** button, then
   **Send this page to Brochures**. The first time on each site, the
   browser asks permission for that site only (so its photos can be
   copied) — choose **Allow**. The extension has no permission for
   other sites.
4. A dark banner at the top of the listing page shows progress. Do not
   close that tab until the banner says it is sent.
5. Switch to the app tab: **Check details** shows everything that was
   collected, photos included. Fix anything wrong, tick the
   authorization box, and continue as normal.

If the app tab does not confirm, the banner turns red and a
`listing-capture.json` file downloads (photos inside it). Upload that
file in the app: Create Brochure → capture tab. Nothing is lost
silently.

## Rules it follows

- Only capture listings **you are allowed to use** — the app still asks
  you to confirm that before a brochure is made.
- It reads only the page you opened and clicked on. It never bypasses
  logins, CAPTCHAs, paywalls or site rules.
- No app password or token is asked for, stored, or sent anywhere. The
  app imports the capture with your own signed-in session.
- Photos: real gallery photos only (at least 400px), at most 20,
  icons/logos/maps/similar-listing thumbnails skipped. Any photo that
  could not be copied is reported honestly in the banner and in the
  app, with its link sent so the app can try.

## If the app runs at a different address

Click the extension button → **App address** → type the address
(example `http://127.0.0.1:8000`) → **Save**. Normally you never need
this.

## Updating

Replace the folder with the new version, open `edge://extensions`
(or `chrome://extensions`), click the reload icon on the extension
card, then reload the listing tab before capturing again.

---

## اردو خلاصہ

یہ ایکسٹینشن لسٹنگ صفحے کی تفصیلات اور اصل تصاویر ایک کلک سے اسی
کمپیوٹر پر چلنے والی بروشرز ایپ (`http://127.0.0.1:8000`) کو بھیجتی
ہے۔ انسٹال: Edge میں `edge://extensions` کھولیں، **Developer mode**
آن کریں، **Load unpacked** کلک کر کے `brochure-capture-extension`
فولڈر منتخب کریں۔ Chrome میں یہی کام `chrome://extensions` سے کریں۔
استعمال: ایپ کھلی رکھیں، لسٹنگ صفحہ کھولیں، ایکسٹینشن بٹن کلک کریں،
پھر **یہ صفحہ بروشرز کو بھیجیں** دبائیں۔ ایپ والا ٹیب **Check
details** پر کھلے گا۔ صرف وہ لسٹنگ کیپچر کریں جن کے استعمال کی
اجازت ہو؛ لاگ ان یا CAPTCHA کبھی بائی پاس نہیں ہوتے اور آپ کا ایپ
پاس ورڈ کبھی محفوظ نہیں ہوتا۔
