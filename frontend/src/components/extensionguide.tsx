import {useTranslation} from 'react-i18next';

/**
 * Install guide for the Edge/Chrome capture extension, shown inside the
 * capture (bookmarklet) panel. The extension is the route that can
 * copy real gallery photos when the photo CDN blocks the bookmarklet
 * (canvas_blocked / 0 photos). Load-unpacked steps only — the
 * extension is not in the Edge/Chrome stores yet, and the guide says
 * so. Full detail: docs/EXTENSION-CAPTURE.md, extension/README.md.
 */
export function ExtensionGuide() {
  const {t} = useTranslation();
  return (
    <details className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950/40">
      <summary className="cursor-pointer font-bold">
        {t('extGuideTitle')}
      </summary>
      <p className="text-sm text-slate-600 dark:text-slate-300 mt-2">
        {t('extGuideIntro')}
      </p>
      <ol className="list-decimal ms-5 mt-3 space-y-1.5 text-sm">
        <li>{t('extGuideStep1')}</li>
        <li>{t('extGuideStep2')}</li>
        <li>{t('extGuideStep3')}</li>
        <li>{t('extGuideStep4')}</li>
        <li>{t('extGuideStep5')}</li>
      </ol>
      <p className="text-sm text-amber-700 dark:text-amber-300 mt-3">
        {t('extGuideNote')}
      </p>
    </details>
  );
}
