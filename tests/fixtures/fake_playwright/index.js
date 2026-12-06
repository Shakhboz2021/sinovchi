// Soxta Playwright moduli (testlar uchun): brauzer o'rnida qadamlarni yozib boradi, "video" va skrinshot fayllarini yaratadi.
// Selektor "#yoq" yoki matn "yo'q matn" — topilmaydi (yiqilish holati).
const fs = require('fs');
const path = require('path');
const PNG = Buffer.from('89504e470d0a1a0a0000000d4948445200000001000000010806000000', 'hex');
function page(opts) {
  let url = 'about:blank';
  const miss = (s) => { if (String(s).includes('#yoq') || String(s).includes("yo'q matn")) throw new Error(`Timeout: ${s} topilmadi`); };
  return {
    goto: async (u) => { url = u; },
    click: async (s) => { miss(s); },
    fill: async (s) => { miss(s); },
    press: async (s) => { miss(s); },
    waitForSelector: async (s) => { miss(s); },
    waitForURL: async (fn) => { if (!fn(url)) throw new Error('url mos emas: ' + url); },
    waitForTimeout: async () => {},
    screenshot: async ({ path: p }) => fs.writeFileSync(p, PNG),
    url: () => url,
    video: () => ({ path: async () => { const p = path.join(opts.recordVideo.dir, 'v.webm'); fs.writeFileSync(p, 'webm'); return p; } }),
  };
}
module.exports = {
  chromium: {
    launch: async () => ({
      newContext: async (opts) => ({ newPage: async () => page(opts), close: async () => {} }),
      close: async () => {},
    }),
  },
};
