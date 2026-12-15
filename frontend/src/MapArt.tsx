export function MapArt() {
  const pins = [
    [95, 96, 0.49],
    [278, 83, 0.57],
    [188, 124, 1],
  ]
  return (
    <svg className="mapart" viewBox="0 0 350 174" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="pin" x2=".8" y2="1">
          <stop stopColor="#a1ffe7" />
          <stop offset=".55" stopColor="#47ecc0" />
          <stop offset="1" stopColor="#0eb697" />
        </linearGradient>
        <radialGradient id="shadow">
          <stop stopColor="#39eebe" stopOpacity=".7" />
          <stop offset="1" stopColor="#39eebe" stopOpacity="0" />
        </radialGradient>
        <pattern id="blocks" width="95" height="70" patternUnits="userSpaceOnUse">
          <rect x="3" y="3" width="32" height="25" rx="3" fill="#24323d" />
          <rect x="41" y="3" width="51" height="25" rx="3" fill="#1e3039" />
          <rect x="3" y="34" width="58" height="32" rx="3" fill="#23343e" />
          <rect x="67" y="34" width="25" height="32" rx="3" fill="#24303c" />
          <path d="M0 0V70M0 0H95" stroke="#435667" strokeWidth="2" />
        </pattern>
        <radialGradient id="fade">
          <stop offset=".35" stopColor="white" />
          <stop offset="1" stopColor="black" />
        </radialGradient>
        <mask id="crop">
          <ellipse cx="187" cy="93" rx="181" ry="87" fill="url(#fade)" />
        </mask>
      </defs>
      <g mask="url(#crop)">
        <g transform="matrix(.93 -.38 .84 .51 -90 105)">
          <rect x="-100" y="-180" width="600" height="475" fill="url(#blocks)" />
          <path d="M0 160Q80 125 90 60T160 -120" stroke="#17324a" strokeWidth="24" />
          <path d="M0 160Q80 125 90 60T160 -120" stroke="#36617b" strokeWidth="1.5" />
          <path d="M-50 70H450M190 -80V320M-60 140H450" stroke="#435767" strokeWidth="3" />
        </g>
        <g stroke="#52efc0" strokeWidth="1">
          {[34, 72, 114].map((r) => (
            <ellipse key={r} cx="188" cy="124" rx={r} ry={r * 0.49} opacity=".35" />
          ))}
          <path
            d="M95 96L135 120L165 108L188 124L237 103L247 109L298 87L278 83"
            strokeDasharray="4 4"
            strokeWidth="2"
          />
        </g>
      </g>
      {pins.map(([x, y, s]) => (
        <g key={x} transform={`translate(${x} ${y}) scale(${s})`}>
          <ellipse rx="55" ry="23" fill="url(#shadow)" />
          <ellipse rx="14" ry="6" stroke="#83ffdb" strokeWidth="1.4" />
          <path
            d="M0 0C-5 -7 -29 -31 -29 -48a29 29 0 1 1 58 0C29 -31 5 -7 0 0Z"
            fill="url(#pin)"
            stroke="#77ffe0"
          />
          <circle cy="-48" r="12" fill="#103f3b" />
          <circle cy="-48" r="10" fill="#122b32" />
        </g>
      ))}
    </svg>
  )
}
