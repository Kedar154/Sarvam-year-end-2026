export function KaloMark({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" aria-hidden className={className} style={style}>
      <rect width="200" height="200" rx="52" fill="#0d736a" />
      <g fill="none" strokeLinecap="round" strokeWidth="26">
        <path d="M64 47v106" stroke="#fbfdfa" />
        <path d="m97 101 46 51" stroke="#fbfdfa" />
        <path d="m97 97 46-50" stroke="#fcba1f" />
      </g>
    </svg>
  );
}
