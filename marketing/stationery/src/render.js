// Print files from the SVGs: a PDF at the exact size (trim + 3 mm bleed, fonts embedded) and a 300 dpi JPEG.
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..'), ed = path.join(root, 'editable');
const pdfDir = path.join(root, 'print-pdf'), jpgDir = path.join(root, 'jpeg-300dpi');
[pdfDir, jpgDir].forEach(d => fs.mkdirSync(d, { recursive: true }));
const PX = 96 / 25.4;                                  // CSS pixels per millimetre
(async () => {
  const b = await chromium.launch();
  for (const f of fs.readdirSync(ed).filter(f => f.endsWith('.svg')).sort()) {
    const svg = fs.readFileSync(path.join(ed, f), 'utf8');
    const w = +svg.match(/width="([\d.]+)mm"/)[1], h = +svg.match(/height="([\d.]+)mm"/)[1];
    const html = `<!doctype html><html><head><style>@page{size:${w}mm ${h}mm;margin:0}html,body{margin:0;padding:0}
      svg{display:block;width:${w}mm;height:${h}mm}</style></head><body>${svg.replace(/<\?xml[^>]*>/, '')}</body></html>`;
    const p = await b.newPage({ viewport: { width: Math.round(w * PX), height: Math.round(h * PX) }, deviceScaleFactor: 300 / 96 });
    await p.setContent(html); await p.evaluate(() => document.fonts.ready);
    const base = f.replace('.svg', '');
    await p.pdf({ path: path.join(pdfDir, base + '.pdf'), width: `${w}mm`, height: `${h}mm`, printBackground: true, pageRanges: '1' });
    await p.screenshot({ path: path.join(jpgDir, base + '.jpg'), type: 'jpeg', quality: 95, clip: { x: 0, y: 0, width: w * PX, height: h * PX } });
    console.log(base, `${w} x ${h} mm`);
    await p.close();
  }
  await b.close();
})();
