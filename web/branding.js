// Keep the mark decorative so changing the dialog title never affects its accessible name.
const icon = new URL("./icon.svg", import.meta.url);

export function titleMark(selector) {
  return `
    @media (min-width:420px) and (forced-colors:none) {
      ${selector} { display:flex; align-items:center; gap:8px }
      ${selector}::before { content:""; flex:none; width:24px; height:24px;
        background:url("${icon}") center / contain no-repeat }
    }`;
}
