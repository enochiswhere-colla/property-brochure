# What's new in v2.8

- Template PDFs are now small and fast to share: Minimal Editorial and
  Dark Tech PDFs shrank from about 13 MB to about 1 MB, and Bold Poster
  from about 3.8 MB to about 1 MB. All 15 styles now produce PDFs in
  the same ~1 MB class, easy to send to a client on WhatsApp.
- Cause fixed: a nearly invisible full-page grain texture was being
  stored in the PDF as a huge picture on every page. It is removed;
  the dark blackish/brownish gradient designs look the same.
- A guard test prevents the heavy grain overlay from returning.
- Watermark removal unchanged. Straight text only, gradients everywhere,
  styles apply in the browser and match the PDF.
