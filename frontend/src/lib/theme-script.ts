// Runs before first paint (inlined in the root layout) so the saved or system
// theme is applied immediately, with no light-to-dark flash on load.
// Kept in a plain module (not "use client") so the server layout gets the string.
export const THEME_STORAGE_KEY = "ks_theme";

export const themeInitScript = `(function(){try{var t=localStorage.getItem("${THEME_STORAGE_KEY}");if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"}var d=document.documentElement;if(t==="dark"){d.classList.add("dark")}d.style.colorScheme=t}catch(e){}})();`;
