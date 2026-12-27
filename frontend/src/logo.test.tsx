import {render,screen} from '@testing-library/react';
// @ts-ignore - node builtins available under vitest, no @types/node in this project
import {readFileSync} from 'node:fs';
// @ts-ignore
import {join} from 'node:path';
import {LogoMark,Mark} from './components/Logo';
import {getServerUrl,setServerUrl,apiBase} from './lib/api';
const OLD_NAME='codex'+'fuse'; // removed product name, must never reappear

const pub=(p:string)=>readFileSync(join((globalThis as any).process.cwd(),'public',p),'utf8');

describe('logo mark (no name, no wordmark)',()=>{
  it('renders an abstract mark with no text at all',()=>{
    render(<LogoMark size={96}/>);
    expect(screen.getByTestId('logo-mark')).toBeInTheDocument();
    expect(document.body.textContent).toBe('');
    expect(document.querySelector('text')).toBeNull();
  });
  it('animated variant also carries no text',()=>{
    render(<LogoMark size={136} animated/>);
    expect(screen.getByTestId('logo-mark')).toBeInTheDocument();
    expect(document.body.textContent).toBe('');
  });
  it('Mark alias still works for existing screens',()=>{
    render(<Mark size={40}/>);
    expect(screen.getByTestId('logo-mark')).toHaveAttribute('aria-hidden','true');
    expect(document.body.textContent).toBe('');
  });
  it('favicon.svg is the same mark with no text element',()=>{
    const svg=pub('favicon.svg');
    expect(svg).toContain('<svg');
    expect(svg).not.toContain('<text');
    expect(svg.toLowerCase()).not.toContain(OLD_NAME);
  });
  it('manifest uses the new icons and warm dark splash colours, plain label only',()=>{
    const m=JSON.parse(pub('manifest.webmanifest'));
    expect(m.name).toBe('Brochures');
    expect(m.background_color).toBe('#17120d');
    expect(m.theme_color).toBe('#17120d');
    const srcs=m.icons.map((i:any)=>i.src);
    expect(srcs).toContain('/favicon.svg');
    expect(srcs).toContain('/icons/icon-512.png');
    expect(srcs).toContain('/icons/maskable-512.png');
    expect(JSON.stringify(m).toLowerCase()).not.toContain(OLD_NAME);
  });
  it('index.html links favicon and iOS splash images, no old name',()=>{
    const html=readFileSync(join((globalThis as any).process.cwd(),'index.html'),'utf8');
    expect(html).toContain('/favicon.svg');
    expect(html).toContain('apple-touch-startup-image');
    expect(html).toContain('/splash/splash-1170x2532.png');
    expect(html.toLowerCase()).not.toContain(OLD_NAME);
  });
});

describe('configurable server address (phone app)',()=>{
  beforeEach(()=>localStorage.clear());
  it('defaults to same-origin /api',()=>{
    expect(getServerUrl()).toBe('');
    expect(apiBase()).toBe('/api');
  });
  it('normalizes and remembers a LAN server address',()=>{
    expect(setServerUrl('192.168.1.10:8000/')).toBe('http://192.168.1.10:8000');
    expect(getServerUrl()).toBe('http://192.168.1.10:8000');
    expect(apiBase()).toBe('http://192.168.1.10:8000/api');
  });
  it('keeps https and clears back to same-origin',()=>{
    setServerUrl('https://example.com');
    expect(apiBase()).toBe('https://example.com/api');
    setServerUrl('  ');
    expect(apiBase()).toBe('/api');
  });
});
