// Renders a Tegaki SVG to transparent PNG frames by seeking its SMIL animations.
// Called by jarvis_tools.handwriting_title(); NODE_PATH points at the folder
// that holds puppeteer-core.
const fs = require("fs");
const path = require("path");
const puppeteer = require("puppeteer-core");

function arg(name, fallback) {
  const index = process.argv.indexOf("--" + name);
  return index > 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

function chromePath() {
  const candidates = [
    process.env.CHROME_PATH,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  ];
  for (const candidate of candidates) {
    if (candidate && fs.existsSync(candidate)) return candidate;
  }
  throw new Error("Chrome or Edge was not found; set CHROME_PATH");
}

(async () => {
  const svgPath = arg("svg");
  const outDir = arg("out");
  const width = parseInt(arg("width", "1920"), 10);
  const height = parseInt(arg("height", "1080"), 10);
  const fps = parseInt(arg("fps", "30"), 10);
  const seconds = parseFloat(arg("duration", "0"));
  const position = arg("position", "center");
  if (!svgPath || !outDir) throw new Error("--svg and --out are required");

  let svg = fs.readFileSync(svgPath, "utf8");
  const box = /viewBox="([^"]+)"/.exec(svg);
  if (!box) throw new Error("the SVG has no viewBox");
  const [, , vw, vh] = box[1].trim().split(/\s+/).map(Number);
  const scale = Math.min((width * 0.82) / vw, (height * 0.55) / vh);
  const svgWidth = Math.round(vw * scale);
  const svgHeight = Math.round(vh * scale);

  const align = { center: "center", top: "flex-start", bottom: "flex-end" }[position] || "center";
  const html = `<!doctype html><html><head><meta charset="utf-8"><style>
    html,body{margin:0;padding:0;width:${width}px;height:${height}px;background:transparent;overflow:hidden}
    #wrap{position:absolute;inset:0;display:flex;align-items:${align};justify-content:center;padding:4% 0;box-sizing:border-box}
    svg{width:${svgWidth}px;height:${svgHeight}px;display:block}
  </style></head><body><div id="wrap">${svg}</div></body></html>`;

  fs.mkdirSync(outDir, { recursive: true });
  const browser = await puppeteer.launch({
    executablePath: chromePath(),
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--hide-scrollbars", "--force-device-scale-factor=1"],
  });
  try {
    const page = await browser.newPage();
    await page.setViewport({ width, height, deviceScaleFactor: 1 });
    await page.setContent(html, { waitUntil: "load" });

    const animationMs = await page.evaluate(() => {
      const svg = document.querySelector("svg");
      svg.pauseAnimations();
      let longest = 0;
      svg.querySelectorAll("animate").forEach((node) => {
        const begin = parseFloat(node.getAttribute("begin") || "0") || 0;
        const dur = parseFloat(node.getAttribute("dur") || "0");
        if (Number.isFinite(dur)) longest = Math.max(longest, begin + dur);
      });
      return Math.round(longest * 1000);
    });

    const totalMs = Math.max(animationMs + 1200, Math.round(seconds * 1000));
    const frames = Math.max(1, Math.round((totalMs / 1000) * fps));
    for (let index = 0; index < frames; index += 1) {
      const timeMs = (index / fps) * 1000;
      await page.evaluate((ms) => document.querySelector("svg").setCurrentTime(ms / 1000), timeMs);
      await page.screenshot({
        path: path.join(outDir, `frame_${String(index + 1).padStart(5, "0")}.png`),
        omitBackground: true,
      });
    }
    console.log(JSON.stringify({ frames, fps, animation_ms: animationMs, width, height }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(String(error && error.message ? error.message : error));
  process.exit(1);
});
