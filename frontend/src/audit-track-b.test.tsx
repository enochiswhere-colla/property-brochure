import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {describe, it, expect, vi} from 'vitest';
vi.mock('./lib/api', async (importOriginal: any) => {
  const o = await importOriginal();
  return {...o, api: vi.fn(async () => ({message: 'sent'})), errToast: vi.fn()};
});
import {AuthPage} from './pages/Auth';
import {TemplatePicker, ProfileCompleteness} from './components/setup';
import {Modal, Toasts} from './components/ui';
import {useStore} from './lib/store';
import {TEMPLATES} from './lib/utils';

describe('audit track B fixes', () => {
  it('register with empty company shows a plain error instead of doing nothing', async () => {
    render(<MemoryRouter><AuthPage mode="register" /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', {name: /create account/i}));
    await waitFor(() => expect(screen.getByText(/write your company name/i)).toBeInTheDocument());
  });

  it('password can be shown and hidden', () => {
    render(<MemoryRouter><AuthPage mode="login" /></MemoryRouter>);
    const pw = screen.getByLabelText(/^password$/i) as HTMLInputElement;
    expect(pw.type).toBe('password');
    fireEvent.click(screen.getByRole('button', {name: /show password/i}));
    expect(pw.type).toBe('text');
    fireEvent.click(screen.getByRole('button', {name: /hide password/i}));
    expect(pw.type).toBe('password');
  });

  it('language buttons report which language is current', () => {
    render(<MemoryRouter><AuthPage mode="login" /></MemoryRouter>);
    expect(screen.getByRole('button', {name: 'English'})).toHaveAttribute('aria-pressed', 'true');
  });

  it('template picker arrow keys move and select', () => {
    const onChange = vi.fn();
    render(<TemplatePicker templates={TEMPLATES.slice(0, 3) as any} value={TEMPLATES[0].id} onChange={onChange} />);
    const radios = screen.getAllByRole('radio');
    radios[0].focus();
    fireEvent.keyDown(radios[0], {key: 'ArrowRight'});
    expect(onChange).toHaveBeenCalledWith(TEMPLATES[1].id);
    expect(radios[1]).toHaveFocus();
    expect(radios[1]).toHaveAttribute('tabindex', '-1');
  });

  it('complete profile says complete and shows no complete-profile link', () => {
    const full = {name: 'Acme', logo_url: '/l.png', phones: ['0300'], whatsapp: '0300',
      email: 'a@b.example', website: 'https://example.com', address: 'Karachi', tagline: 'Homes'};
    render(<MemoryRouter><ProfileCompleteness profile={full} /></MemoryRouter>);
    expect(screen.getByText(/profile is complete/i)).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('modal is labelled by its heading and locks body scroll', () => {
    const {unmount} = render(<Modal title="Crop" onClose={() => {}}><button>Apply</button></Modal>);
    expect(screen.getByRole('dialog', {name: 'Crop'})).toBeInTheDocument();
    expect(document.body.style.overflow).toBe('hidden');
    unmount();
    expect(document.body.style.overflow).toBe('');
  });

  it('error toasts are alerts with a translated dismiss button', () => {
    useStore.setState({toasts: [{id: 1, msg: 'Boom', kind: 'err'}]});
    render(<Toasts />);
    expect(screen.getByRole('alert')).toHaveTextContent('Boom');
    expect(screen.getByRole('button', {name: /dismiss/i})).toBeInTheDocument();
    useStore.setState({toasts: []});
  });
});
