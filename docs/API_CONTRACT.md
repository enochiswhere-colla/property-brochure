# Real Estate Brochure Generator API Contract (v1)
Base: `/api`. JSON. Auth: `Authorization: Bearer <access_jwt>`; refresh via httpOnly cookie `app_refresh` (POST /api/auth/refresh). Errors: `{detail, code, fix}` plain language.

## Auth
- POST /auth/register {org_name,name,email,password} → {access_token,user,organization}
- POST /auth/login {email,password} → same (+refresh cookie). Lockout after failures.
- POST /auth/logout, POST /auth/refresh → {access_token}
- GET /auth/me → {user,organization,role}
- POST /auth/password-reset/request {email} → {message} (token emailed if SMTP set; local mode: written to server log file, never returned in prod mode flag)
- POST /auth/password-reset/confirm {token,new_password}
- DELETE /auth/account {password} → deletes org data (owner only)

## Dashboard/settings
- GET /dashboard → {counts:{brochures,drafts,properties,images}, recent_brochures[], recent_properties[], usage:{storage_bytes}}
- GET /settings → {language,theme,ai:{enabled,provider,model,base_url},retention_days,format:{currency,locale}}
- PUT /settings (partial)
- GET /audit → [{action,detail,created_at}]

## Company profiles
- GET /profiles → [] ; POST /profiles ; GET/PUT/DELETE /profiles/{id}
  fields: name,tagline,phones[],whatsapp,email,address,website,social{},colors{primary,secondary,accent},font,footer,language,default_template,logo_url
- POST /profiles/{id}/logo (multipart file) → validates type/size, transparency check → {logo_url,has_transparency,warnings[]}
- GET /profiles/{id}/logo-file (auth, org-scoped)

## Extraction / properties
Property object: {id,source_url,extracted_at,status,warnings[],completeness,conflicts[],
 fields:{ <name>:{value,unit,source,source_ref,confidence,verified_by_user,original_text} },
 features:[field...], amenities:[], nearby:[], previous_branding:{}, images:[Image]}
Field names: title,category,purpose,price_amount,price_currency,price_period,price_per_unit,country,city,area_name,address,latitude,longitude,area_value,area_unit,bedrooms,bathrooms,floors,kitchens,parking,construction_year,construction_status,finish,description_original,description_clean,listing_id,agent_name,agency_name,agent_phone
Field `source` is per-field provenance: json-ld | embedded-json | microdata | meta | dom | text | url | screenshot_ocr | manual | ai_derived (the import method stays in `extraction.method`). `extraction` also carries `provenance` (field counts per source kind) and, when status is not `successful`, `fallbacks`: [paste_text, upload_html, bookmarklet_capture, screenshot, manual]. Missing facts stay absent and are listed in `extraction.missing` — never invented.
- POST /extract/url {url} → {job_id} ; GET /jobs/{id} → {status:queued|running|done|failed|blocked,progress,message,property_id,error,fix}
- POST /extract/paste {content,kind:"text"|"html",source_url?} → {property}
- POST /extract/upload-html (multipart file, source_url?) → {property} (an image file here is routed to screenshot OCR)
- POST /extract/screenshot (multipart file, ocr_text?, source_url?) → {property}; ocr_text may carry the phone app's on-device OCR result, otherwise the server OCRs with free Tesseract when installed; 422 `ocr_unavailable`/`ocr_empty` with a plain-language fix when no text can be read
- POST /extract/manual {fields:{...plain values}} → {property}
- GET /properties, GET /properties/{id}, PATCH /properties/{id} {fields:{name:{value,verified_by_user}},features,amenities} , DELETE
- POST /properties/{id}/attest {authorized:true} → audit-logged

## Images
Image: {id,url,thumb_url,width,height,bytes,caption,included,is_main,sort_order,warnings[],source,
 clean_status, clean_confidence, clean_method, clean_progress, clean_coverage, clean_regions[],
 clean_error, clean_cached, cleaned_url, cleaned_thumb_url, original_url,
 rights_status, rights_confirmed, rights_confirmed_at, rights_notice, auto_clean,
 source_url, source_site, content_hash}
- POST /properties/{id}/images (multipart files[], optional form rights_status) ; GET list
- PATCH /images/{id} {caption,included,is_main,sort_order,rights_status,auto_clean,confirm_rights}
- POST /images/reorder {property_id,ordered_ids[]}
- POST /images/{id}/transform {rotate?,crop?{x,y,w,h}} → new working copy (resets clean state, re-checks)
- DELETE /images/{id}
- GET /images/{id}/file and /thumb (auth org-scoped; also ?token= for <img> via short-lived signed token endpoint POST /images/{id}/signed-url). /file serves the cleaned copy when clean_status=cleaned, else the original. /original-file always serves the original; /cleaned-file and /cleaned-thumb serve the cleaned copy.

## Watermark auto-clean
Automatic source logo/watermark removal per photo (no manual painting). Originals are never
overwritten. clean_status: none|pending|cleaning|cleaned|flagged|kept_original|failed.
Confidence gate 0.65: >= → cleaned used automatically; detected but < → flagged (brochure uses
the ORIGINAL until POST use-cleaned). Rights gate: cleaning runs only when rights_status is
own|partner|permission|licensed or the user confirmed reuse rights (confirm_rights / property
attest; confirmation timestamp recorded). Unknown rights → detection only + rights_notice flag.
Auto-clean defaults ON (org settings.watermark.auto_clean, per-brochure settings.auto_clean,
per-image auto_clean toggle). Duplicate photos (same content_hash) reuse the earlier clean.
- POST /images/{id}/clean {confirm_rights?, prefer?:"auto"|"fast"|"ai"} → 202 clean-status object
- POST /images/{id}/keep-original → status kept_original
- POST /images/{id}/use-cleaned → accept flagged cleaned copy (409 if none yet)
- GET /images/{id}/clean-status → {status, progress 0..1, confidence, method, coverage, regions, cached, rights_status, rights_confirmed, rights_notice, error, cleaned_url, original_url, image}
- GET /watermark/ai-status → {model_ready, model_size_mb, model_expected_size_mb, runtime_available, model_present, setup_status, setup_progress, setup_error, engine_available, fast_available}
- POST /watermark/ai-setup (owner/admin) → 202, one-time ~208 MB LaMa model download; progress via ai-status. The app runs without it (Fast OpenCV clean).

## Branding
- POST /branding/propose {property_id,profile_id} → {changes:[{id,kind,field,original,replacement,reason}],warnings[]}
- POST /branding/apply {property_id,profile_id,change_ids[],attestation:true,add_source_credit:bool} → {property,summary[]}

## Templates & brochures
- GET /templates → 15 v2.5 designs [{id,name,description,best_for,thumb_url,layouts:["a4","digital"],structure,accent,colors,paper,ink,gradient,align,price_style,price_bg,head_font,body_font,label_font,fonts,font}]; template_id accepts only these 15 — a legacy (pre-v2.5) id on create/update/profile/import migrates to minimal-editorial, unknown ids are 400
- POST /brochures {property_id,profile_id,template_id,layout,language,settings{blocks[],block_order[],title_override,description_override,footer,colors,font,bleed}} → brochure (draft, autosave via PATCH)
- GET /brochures?search=&status=&template=&type= ; GET /brochures/{id}; PATCH; DELETE (soft, undo via POST /brochures/{id}/restore-delete)
- POST /brochures/{id}/duplicate
- POST /brochures/{id}/preview → {pages:[{image_url}],html_url} (rendered page images, same engine)
- POST /brochures/{id}/render {format:"pdf"|"png"|"jpg"} → {job_id}; GET /jobs/{id}; GET /brochures/{id}/download?format=pdf
- GET /brochures/{id}/revisions; POST /brochures/{id}/revisions/{rev}/restore
- POST /brochures/{id}/finalize

## Backup/export
- GET /export → ZIP download (JSON+files)
- POST /restore (multipart ZIP)
- POST /backup → {backup_id}; GET /backups

## Misc
- GET /health → {status,version,db}
- GET /bookmarklet → {code} JS bookmarklet sending current page HTML to /extract/paste (user-initiated)
- POST /ai/polish {property_id} → optional Layer2; 501 with fix message if not configured; facts-lock validated.
