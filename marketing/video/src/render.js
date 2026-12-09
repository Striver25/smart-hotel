// Render StaySuite adverts to MP4:  node render.js <ad|all> <v|s|h|all> [outdir] [--stills]
//   Contact on the end card (optional):  STAYSUITE_CONTACT="WhatsApp +234 ..." node render.js all all .
//   v = 9:16 (Reels, TikTok, Status, Shorts)   s = 1:1 (feed posts)   h = 16:9 (YouTube, LinkedIn, screens)
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path'), fs = require('fs');
const SIZES = { v: [1080, 1920], s: [1080, 1080], h: [1920, 1080] };
const LABEL = { v: '9x16', s: '1x1', h: '16x9' };
const FPS = 30;
(async () => {
  const [adArg = 'all', fmtArg = 'all', out = path.join(__dirname, '..'), flag] = process.argv.slice(2);
  const src = fs.readFileSync(path.join(__dirname, 'ads.js'), 'utf8');
  const all = [...src.matchAll(/^  "([\w-]+)": \{/gm)].map(m => m[1]);
  const ads = adArg === 'all' ? all : adArg.split(',');
  const fmts = fmtArg === 'all' ? ['v', 's', 'h'] : fmtArg.split(',');
  const browser = await chromium.launch();
  for (const ad of ads) for (const f of fmts) {
    if (ad === 'showreel' && f !== 'h') continue;          // the showreel is for 16:9 screens only
    const [w, h] = SIZES[f];
    const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    await page.goto('file://' + path.join(__dirname, 'index.html') + `?ad=${ad}&fmt=${f}&contact=${encodeURIComponent(process.env.STAYSUITE_CONTACT || '')}`);
    const dur = await page.evaluate(() => window.ready);
    const name = `StaySuite-${ad.replace(/^(\d)-/, 'Ad$1-')}-${LABEL[f]}`;
    if (flag === '--stills') {                              // one frame near the end of each scene, for checking
      let t = 0; const durs = await page.evaluate(n => ADS[n].scenes.map(s => s.dur), ad);
      for (let i = 0; i < durs.length; i++) {
        await page.evaluate(x => seek(x), t + durs[i] * 0.8); t += durs[i];
        await page.screenshot({ path: path.join(out, `${name}-s${i}.jpg`), type: 'jpeg', quality: 80 });
      }
      await page.close(); continue;
    }
    const file = path.join(out, name + '.mp4');
    const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'mjpeg', '-i', '-',
      '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000', '-shortest',
      '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-profile:v', 'high', '-r', String(FPS),
      '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', file], { stdio: ['pipe', 'inherit', 'inherit'] });
    const frames = Math.round(dur * FPS);
    for (let i = 0; i < frames; i++) {
      await page.evaluate(x => seek(x), i / FPS);
      const buf = await page.screenshot({ type: 'jpeg', quality: 93 });
      if (!ff.stdin.write(buf)) await new Promise(r => ff.stdin.once('drain', r));
    }
    ff.stdin.end(); await new Promise(r => ff.on('close', r));
    await page.evaluate(x => seek(x), 2.6);                // poster frame: the opening headline
    await page.screenshot({ path: path.join(out, name + '-poster.jpg'), type: 'jpeg', quality: 88 });
    console.log(`${name}.mp4  ${dur.toFixed(1)} s  ${(fs.statSync(file).size / 1e6).toFixed(1)} MB`);
    await page.close();
  }
  await browser.close();
})();
