import {render,screen} from '@testing-library/react';import {describe,it,expect} from 'vitest';
import {contrast,fmtBytes,TEMPLATES,asArray,DEFAULT_TEMPLATE_ID} from './lib/utils';import {Mark,Empty,TemplateThumb} from './components/ui';import {resources} from './lib/i18n';
describe('utils',()=>{it('contrast black/white is 21',()=>expect(contrast('#000000','#ffffff')).toBeCloseTo(21,0));
 it('formats bytes',()=>expect(fmtBytes(2048)).toContain('KB'));
 it('fifteen templates with layouts, minimal-editorial default',()=>{expect(TEMPLATES).toHaveLength(15);expect(TEMPLATES[0].id).toBe(DEFAULT_TEMPLATE_ID);expect(DEFAULT_TEMPLATE_ID).toBe('minimal-editorial');TEMPLATES.forEach(x=>{expect(x.layouts).toEqual(['a4','digital']);expect(x.description).toMatch(/^Best for/);expect(x.description_ur).toBeTruthy();expect(x.name_ur).toBeTruthy()})});
 it('asArray normalizes',()=>{expect(asArray([1])).toEqual([1]);expect(asArray({items:[2]})).toEqual([2]);expect(asArray(null)).toEqual([])})});
describe('components',()=>{it('mark has no wordmark text and is decorative for screen readers',()=>{render(<Mark/>);expect(screen.getByTestId('logo-mark')).toHaveAttribute('aria-hidden','true');expect(document.body.textContent).toBe('')});
 it('empty state',()=>{render(<Empty title="Nothing" body="Create one"/>);expect(screen.getByText('Nothing')).toBeInTheDocument()});
 it('template thumb renders',()=>{const{container}=render(<TemplateThumb tpl={TEMPLATES[0]}/>);expect(container.firstChild).toBeTruthy()})});
describe('i18n',()=>{it('ur has every en key, non-empty',()=>{const en=Object.keys(resources.en.translation),ur=resources.ur.translation as any;
 en.forEach(k=>{expect(ur[k],k).toBeTruthy()});expect(en.length).toBeGreaterThan(60)})});
import {fireEvent} from '@testing-library/react';import {MemoryRouter} from 'react-router-dom';import {vi} from 'vitest';
import {CONTACT_KEYS,ContactControls,ProfileHint,defaultContactVisibility,normalizeContactVisibility,normalizeQrTarget,missingProfileFields,contactSettingsFrom} from './components/contact';
describe('contact visibility',()=>{
 it('defaults all ten details to shown',()=>{const v=defaultContactVisibility();expect(CONTACT_KEYS).toHaveLength(10);
  CONTACT_KEYS.forEach(k=>expect(v[k]).toBe(true));expect(normalizeContactVisibility(undefined)).toEqual(v);
  expect(normalizeContactVisibility(null)).toEqual(v);expect(normalizeContactVisibility('junk')).toEqual(v)});
 it('only explicit false hides a detail',()=>{const v=normalizeContactVisibility({qr:false,phone:false,email:undefined,name:'yes'});
  expect(v.qr).toBe(false);expect(v.phone).toBe(false);expect(v.email).toBe(true);expect(v.name).toBe(true);expect(v.logo).toBe(true)});
 it('qr target validates with whatsapp default',()=>{expect(normalizeQrTarget('website')).toBe('website');
  expect(normalizeQrTarget('source')).toBe('source');expect(normalizeQrTarget('bogus')).toBe('whatsapp');expect(normalizeQrTarget(undefined)).toBe('whatsapp')});
 it('contactSettingsFrom reads saved settings and legacy footer',()=>{
  expect(contactSettingsFrom({footer:'old footer'})).toMatchObject({footer_override:'old footer',tagline_override:'',qr_target:'whatsapp'});
  expect(contactSettingsFrom({footer_override:'new',footer:'old',tagline_override:'tag',qr_target:'phone',contact_visibility:{qr:false}}))
   .toMatchObject({footer_override:'new',tagline_override:'tag',qr_target:'phone'});
  expect(contactSettingsFrom(null).contact_visibility).toEqual(defaultContactVisibility())});
 it('controls render checked toggles and report changes',()=>{const onChange=vi.fn();
  render(<ContactControls value={{}} profile={{footer:'Profile footer',tagline:'Profile tagline'}} onChange={onChange}/>);
  const boxes=screen.getAllByRole('checkbox');expect(boxes).toHaveLength(10);
  boxes.forEach(b=>expect(b).toBeChecked());
  fireEvent.click(screen.getByLabelText('QR code'));
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({contact_visibility:expect.objectContaining({qr:false,logo:true})}));
  fireEvent.change(screen.getByLabelText(/QR code opens/),{target:{value:'website'}});
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({qr_target:'website'}));
  fireEvent.change(screen.getByLabelText(/Footer for this brochure/),{target:{value:'Call us'}});
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({footer_override:'Call us'}));
  fireEvent.change(screen.getByLabelText(/Tagline for this brochure/),{target:{value:'Homes first'}});
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({tagline_override:'Homes first'}))});
});
describe('profile completeness hint',()=>{
 const full={logo_url:'/logo.png',phones:['0300 1234567'],whatsapp:'0300 1234567',email:'a@b.example',website:'https://example.com'};
 it('complete profile has nothing missing',()=>expect(missingProfileFields(full)).toEqual([]));
 it('empty or absent profile misses all five',()=>{const all=['logo','phone','whatsapp','email','website'];
  expect(missingProfileFields(null)).toEqual(all);expect(missingProfileFields({phones:['']})).toEqual(all)});
 it('partial profile lists only the gaps',()=>expect(missingProfileFields({...full,email:' ',website:''})).toEqual(['email','website']));
 it('hint links to profile and hides when complete',()=>{
  const{container,rerender}=render(<MemoryRouter><ProfileHint profile={{phones:[]}}/></MemoryRouter>);
  expect(screen.getByText(/missing/)).toBeInTheDocument();
  expect(screen.getByRole('link',{name:/Complete your company profile/})).toHaveAttribute('href','/profile');
  rerender(<MemoryRouter><ProfileHint profile={full}/></MemoryRouter>);
  expect(container.textContent).toBe('')});
});
