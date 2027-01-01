/* Original, self-contained product drawings for the offline test fixture. */
"use strict";
function illustration(product, color) {
  const palette = {
    pine: "#618367", ridge: "#c87845", fern: "#acac68", alpine: "#4a6072",
    drift: "#a19279", lake: "#779b94", dawn: "#e2ae53", peak: "#566779", mist: "#d79751"
  };
  const hue = color || palette[product.sku] || "#888";
  const art = {
    pack: `
      <rect x="83" y="12" width="34" height="30" rx="14" fill="none" stroke="#34423b" stroke-width="6"/>
      <rect x="45" y="58" width="110" height="69" rx="15" fill="#35443e"/>
      <path d="M52 48Q51 21 99 22T148 48L144 124Q139 140 99 140T56 124Z" fill="currentColor"/>
      <path d="M56 88H144L141 122Q140 135 100 135T59 122Z" fill="#17271c" opacity=".19"/>
      <rect x="65" y="71" width="70" height="51" rx="12" fill="currentColor" stroke="#25352b" stroke-opacity=".3"/>
      <path d="M66 85H134M54 51Q99 63 146 51" fill="none" stroke="#26372c" stroke-width="3"/>
      <path d="M72 31V66M128 31V66" stroke="#314538" stroke-width="7"/>
      <path d="M73 53H71M129 53H127" stroke="#ddd6b7" stroke-width="10"/>
      <path d="M93 103 100 95 107 103 100 111Z" fill="#daccaf"/>
      <path d="M64 32Q92 20 136 31L140 40Q92 33 59 44Z" fill="white" opacity=".1"/>`,
    tent: `
      <path d="M11 117Q63 32 112 25L143 39 191 125 88 139Z" fill="currentColor"/>
      <path d="M84 138Q103 62 142 39 170 59 191 125Z" fill="#25372d" opacity=".22"/>
      <path d="M105 135Q124 71 143 55L174 128Z" fill="#23342f"/>
      <path d="M146 57 133 111 106 135Z" fill="#52675a"/>
      <path d="M12 116Q72 30 137 34 161 39 191 125M86 139Q107 63 140 36L46 124" stroke="#3b473d" stroke-width="3" fill="none"/>
      <path d="M11 113 85 133 191 121V129L85 143 11 120Z" fill="#37443a"/>
      <path d="M40 106 74 61 110 53 70 110Z" fill="white" opacity=".13"/>
      <path d="M7 132 41 80M167 66 197 135" fill="none" stroke="#6a6457" stroke-width="1.5"/>`,
    lamp: `
      <path d="M60 70V51Q54 12 100 12T140 51V70" fill="none" stroke="#3f493e" stroke-width="5"/>
      <rect x="65" y="55" width="70" height="65" rx="18" fill="#fff4c3" stroke="#384138" stroke-width="3"/>
      <rect x="85" y="58" width="30" height="55" rx="13" fill="white"/>
      <path d="M65 50 82 27H118L135 50 145 61H55Z" fill="currentColor"/>
      <path d="M67 62 126 118M133 62 74 118" stroke="#465144" stroke-width="3"/>
      <rect x="59" y="111" width="82" height="26" rx="9" fill="currentColor"/>
      <rect x="70" y="133" width="60" height="6" rx="2" fill="#343d34"/>
      <circle cx="100" cy="123" r="7" fill="#384138"/>`,
    pole: `
      <g transform="rotate(32 100 80)">
        <path d="M78 23V145M122 12V135" stroke="currentColor" stroke-width="7"/>
        <path d="M78 91V145M122 90V135" stroke="#36413c" stroke-width="4"/>
        <path d="M78 25q-30-8-20 16t20-16M122 14q-30-8-20 16t20-16" fill="none" stroke="#465446" stroke-width="4"/>
        <path d="M78 19V52M122 9V42" stroke="#bd8c53" stroke-width="13" stroke-linecap="round"/>
        <path d="M68 131H88M112 121H132" stroke="#344039" stroke-width="5" stroke-linecap="round"/>
      </g>`,
    bottle: `
      <path d="M96 22Q112-3 132 16 139 29 115 37" fill="none" stroke="#37433d" stroke-width="5"/>
      <path d="M75 38 84 28H116L125 38Q136 44 136 60V124Q136 140 100 140T64 124V60Q64 44 75 38Z" fill="currentColor"/>
      <rect x="77" y="15" width="46" height="20" rx="5" fill="#37433d"/>
      <path d="M80 53V122" stroke="white" opacity=".18" stroke-width="8" stroke-linecap="round"/>
      <path d="M91 94 102 76 113 94Z" fill="#f5f1da"/>`
  };
  return `<svg viewBox="0 0 200 160" aria-hidden="true" style="color:${hue}">
    <ellipse cx="100" cy="141" rx="67" ry="8" fill="#26392d" opacity=".09"/>
    ${art[product.icon]}</svg>`;
}
