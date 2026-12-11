import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './styles/index.css';

// Normalize direct non-hash URL visits (e.g., /logs?q=123) into HashRouter routes
if (!window.location.hash) {
  const match = window.location.pathname.match(/\/(tasks(?:\/\d+)?|logs|settings|about)\/?$/);
  if (match) {
    const target = `#/${match[1]}${window.location.search}`;
    const baseHref = document.querySelector('base')?.getAttribute('href') || '/';
    window.history.replaceState(null, '', `${baseHref}${target}`);
  }
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
