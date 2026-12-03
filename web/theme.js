// Applies the saved theme as early as possible (no inline script under the CSP).
const saved = localStorage.getItem('sdo-theme');
if (saved === 'light') document.documentElement.dataset.theme = 'light';
