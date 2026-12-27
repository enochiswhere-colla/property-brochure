import React from 'react';import ReactDOM from 'react-dom/client';import {BrowserRouter} from 'react-router-dom';import {QueryClient,QueryClientProvider} from '@tanstack/react-query';
import './index.css';import './lib/i18n';import App from './App';
if(localStorage.getItem('app_theme')==='dark')document.documentElement.classList.add('dark');
const qc=new QueryClient({defaultOptions:{queries:{retry:1,staleTime:15000}}});
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><QueryClientProvider client={qc}><BrowserRouter><App/></BrowserRouter></QueryClientProvider></React.StrictMode>);
if('serviceWorker' in navigator&&import.meta.env.PROD)addEventListener('load',()=>navigator.serviceWorker.register('/sw.js').catch(()=>{}));
