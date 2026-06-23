// utils/theme-toggler.js
export function toggleNightMode(isNightMode) {
  document.documentElement.style.setProperty('--bg', isNightMode ? '#000' : '#0A0A0A');
  document.documentElement.style.setProperty('--gold', isNightMode ? '#FF0' : '#C8A84E');
}
