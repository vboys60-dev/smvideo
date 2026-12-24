# 第三方前端函式庫

不用 npm、不用建置；檔案原封不動放在這裡。

## wavesurfer.js 7.12.12（BSD-3-Clause）

- 來源：<https://registry.npmjs.org/wavesurfer.js/-/wavesurfer.js-7.12.12.tgz>（`npm pack wavesurfer.js@7.12.12`）
- 套件 integrity：`sha512-fyKNuREQTliCl4b9w7pUzpFXQIkX5tcdYu1o6vBdH+NlUXvTxshvfbG2hj8OxDevzQNZlDTHzZGyAT3FhuutWw==`
- 授權：`wavesurfer/LICENSE`

| 本專案的檔案 | 套件內路徑 | sha256 |
|---|---|---|
| `wavesurfer/wavesurfer.esm.js` | `dist/wavesurfer.esm.js` | `1bca765cc75bc4af079ecd1b2edd659b155e5d1715e75a29d68272d9f141f951` |
| `wavesurfer/plugins/regions.esm.js` | `dist/plugins/regions.esm.js` | `14780f7d3f7cabfc4fb9a37ddf81c4fcc1045cfdb0b93c4a8c4c6acd52d03a7f` |
| `wavesurfer/plugins/timeline.esm.js` | `dist/plugins/timeline.esm.js` | `86355f84bb5d4679db729164c6c2d9d2435a33d6d77206532a454983aff65cc3` |

使用方式（從 `js/views/`）：

```js
import WaveSurfer from "../../vendor/wavesurfer/wavesurfer.esm.js";
import TimelinePlugin from "../../vendor/wavesurfer/plugins/timeline.esm.js";
```

升級時：重新 `npm pack`、覆蓋上表檔案與 `LICENSE`、更新版本與雜湊。
