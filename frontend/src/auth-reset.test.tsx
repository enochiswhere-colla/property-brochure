import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {vi} from 'vitest';
vi.mock('./lib/api',async(importOriginal:any)=>{const o=await importOriginal();return{...o,api:vi.fn(async()=>({message:'sent'})),errToast:vi.fn()}});
import {AuthPage} from './pages/Auth';
import {api} from './lib/api';
describe('password reset submit (audit v3.1)',()=>{
  it('reset request submits with email only, no password field needed',async()=>{
    render(<MemoryRouter initialEntries={['/reset']}><AuthPage mode="reset"/></MemoryRouter>);
    fireEvent.change(screen.getByLabelText(/email/i),{target:{value:'a@b.com'}});
    fireEvent.click(screen.getByRole('button',{name:/send reset/i}));
    await waitFor(()=>expect(api).toHaveBeenCalledWith('/auth/password-reset/request',expect.objectContaining({method:'POST'})));
  });
  it('emailed reset link submits with new password only',async()=>{
    render(<MemoryRouter initialEntries={['/reset?token=abc123']}><AuthPage mode="reset"/></MemoryRouter>);
    fireEvent.change(screen.getByLabelText(/new password/i),{target:{value:'longenough1'}});
    fireEvent.click(screen.getByRole('button',{name:/reset password/i}));
    await waitFor(()=>expect(api).toHaveBeenCalledWith('/auth/password-reset/confirm',expect.objectContaining({method:'POST'})));
  });
});
