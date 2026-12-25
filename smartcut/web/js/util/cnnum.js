// 阿拉伯數字 → 中文數字（單元編號用）；100 以上原樣輸出。

const CN = "零一二三四五六七八九";

export function cnNumber(n) {
  if (n < 10) return CN[n];
  if (n < 100) {
    const tens = Math.floor(n / 10);
    return `${tens > 1 ? CN[tens] : ""}十${n % 10 ? CN[n % 10] : ""}`;
  }
  return String(n);
}
