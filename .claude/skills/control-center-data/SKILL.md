---
name: control-center-data
description: >
  Cập nhật data Control Center từ Figma cho app hybrid-control-center: kiểm tra Figma token, export icon
  category mới vào category_common/, tải lại Animation Control Center (tùy chọn), crawl bộ Control Center
  theo stt (banner + data.zip) và ghi 3 file control/data.json, data_cdn.json, data_github.json. Dùng khi
  user nói "update data control center", "crawl bộ 304-310", "thêm category mới", "export từ Figma",
  "cập nhật data remote config control center".
---

# Control Center data: Figma → `control/`

Repo này (`infinity-lutech/control_data`) chứa data cho key Remote Config `control_center_data` của app
`hybrid-control-center`. Mọi thao tác chạy bằng **một** tool: `tools/cc_data.py`, từ thư mục gốc repo.

| Thứ | Vị trí |
|---|---|
| Bộ Control Center | `control/<category>/<category>_<stt>/` (`banner.webp` + `data.zip`) |
| Icon category | `category_common/ic_cate_<id>.webp` (60×60) |
| Data | `control/data.json` (path tương đối, nguồn gốc) → tool tự sinh `data_cdn.json` + `data_github.json` |
| Animation `.pag` | `Animation Control Center/<stt>/ic_*/` (export cần đủ 10 file / bộ). Bản gốc: [Google Drive](https://drive.google.com/drive/folders/1_99AtuNPxA01lI2OIRsTG-BGD4CyoE-w) |
| Token | `.env`: `FIGMA_TOKEN=...` (gitignored) |
| Figma | file `2OD8WoqtHsqDLi3QqnIcmC`, page "Data Control Center" (bộ nằm dưới text "Link Animation"), icon category ở component "category control center" (page UI) |

Quy tắc:
- Luôn chạy với `PYTHONIOENCODING=utf-8` (console Windows), cần Python 3 + Pillow.
- **Không bao giờ** đọc, in, hay yêu cầu user dán token vào chat. User tự sửa `.env`.
- Luôn `--dry-run` trước, cho user xem bảng kết quả, rồi mới chạy thật.
- Không sửa tay `data_cdn.json` / `data_github.json`: tool ghi lại cả 3 file mỗi lần chạy.

## Bước 1: Kiểm tra Figma token

```bash
PYTHONIOENCODING=utf-8 python tools/cc_data.py token
```

- `Token OK` → sang bước 2, không nói gì thêm về token.
- `Chưa có FIGMA_TOKEN` hoặc `Token KHÔNG dùng được` (403 token hết hạn/sai, 404 tài khoản không có quyền
  vào file) → dừng, hướng dẫn user:
  1. Figma → avatar góc trên trái → **Settings** → tab **Security** → **Personal access tokens** →
     **Generate new token**.
  2. Scope: **File content → Read-only** (`file_content:read`). Không cần scope khác.
  3. Copy token, mở file `.env` ở gốc repo, ghi đúng 1 dòng `FIGMA_TOKEN=figd_...` (thay dòng cũ nếu có).
  4. Tài khoản tạo token phải mở được file Figma ở bảng trên (lỗi 404 = chưa được share file).

  User báo xong → chạy lại lệnh `token` đến khi `Token OK`. Token trong `.env` luôn được ưu tiên hơn biến
  môi trường `FIGMA_TOKEN` của Windows; nếu output ghi nguồn là "biến môi trường" nghĩa là `.env` chưa có token.

## Bước 2: Category mới

Hỏi user: **"Đợt này có category mới không? Nếu có, cho tôi tên category (đúng chữ ở `"subject"` trong
khung infomation của Figma)."**

- Không có → sang bước 3.
- Có → với mỗi category, `id` = subject viết thường (vd `Neon` → `neon`; đây cũng là tên folder
  `control/neon/` mà bước 4 sẽ tạo):

```bash
PYTHONIOENCODING=utf-8 python tools/cc_data.py icon --list            # variant có trong Figma, [có] = đã có file
PYTHONIOENCODING=utf-8 python tools/cc_data.py icon <id>              # vd icon neon
PYTHONIOENCODING=utf-8 python tools/cc_data.py icon <id> --variant <Tên variant>   # tên Figma khác id, vd icon purple --variant Puple
```

- Ghi ra `category_common/ic_cate_<id>.webp` (60×60). Mở file ảnh cho user xem để xác nhận.
- `đã có, không ghi đè` → icon đã tồn tại; chỉ thêm `--force` khi user muốn thay icon.
- `Không thấy variant` → Figma chưa có icon cho category này. Báo user: nhờ designer thêm variant
  `Property 1=<Tên>` vào component "category control center" rồi chạy lại, **hoặc** user tự đặt file webp
  60×60 vào `category_common/ic_cate_<id>.webp`. Category vẫn crawl được ở bước 4, chỉ có `"icon": ""` và
  tool in cảnh báo cuối lần chạy.

Icon phải có **trước** bước 4: tool chỉ điền `icon` cho category mới (category đã có icon thì giữ nguyên).

## Bước 3: Tải lại Animation Control Center (tùy chọn)

Hỏi user: **"Designer có thêm/sửa animation (.pag) cho các bộ sắp crawl không? Nếu có thì cần tải lại folder
Animation Control Center từ Drive trước khi crawl. Bỏ qua nếu không cần."**

- Không / bỏ qua → sang bước 4 (export vẫn tự báo nếu stt nào thiếu `.pag`).
- Có → hướng dẫn user tự làm (agent **không** tự tải, không tự xóa folder):
  1. Mở [Drive Animation Control Center](https://drive.google.com/drive/folders/1_99AtuNPxA01lI2OIRsTG-BGD4CyoE-w),
     chuột phải folder → **Download**. Drive nén thành 1 hoặc nhiều file zip (`...-001.zip`, `...-002.zip`).
  2. Xóa folder `Animation Control Center/` cũ ở gốc repo (thay toàn bộ bằng bản mới).
  3. Giải nén **tất cả** zip vào gốc repo, sao cho có `Animation Control Center/<stt>/ic_flash/ic_flash_on.pag`.

  User báo xong → kiểm tra:

  ```bash
  PYTHONIOENCODING=utf-8 python tools/cc_data.py anim
  git status --short --untracked-files=all -- "Animation Control Center/" | cut -c1-2 | sort | uniq -c
  git ls-files --deleted -- "Animation Control Center/" | cut -d/ -f2 | sort -un
  ```

  - `anim` báo `OK` → báo user số stt (từ … đến …) và số file thêm (`??`) / sửa (`M`) / xóa (`D`).
  - `bị lồng thêm 1 cấp` → user giải nén thừa 1 tầng folder; chuyển các folder `<stt>` lên thẳng
    `Animation Control Center/`, rồi kiểm tra lại.
  - `thiếu N/10 .pag` hoặc `Thiếu stt` → báo user danh sách stt; các stt đó sẽ không export được.
  - Lệnh cuối liệt kê stt **có trong git nhưng không có trong bản mới** → hỏi user có đúng ý không.
    Không đúng → lấy lại bản cũ: `git checkout -- "Animation Control Center/<stt>"`.

## Bước 4: Crawl bộ theo stt

Hỏi user: **"Muốn crawl bộ nào? Cho tôi stt (vd `304`), danh sách (`304,306`) hoặc khoảng (`304-310`)."**
Ghép thành `--only` (vd `304-310` hoặc `1,5-10`).

1. Dry-run, không tải gì:

   ```bash
   PYTHONIOENCODING=utf-8 python tools/cc_data.py export --dry-run --only <stt>
   ```

   Cho user xem bảng `stt | folder | kết quả` và dòng mỗi bộ (subject → folder, số ảnh, labelColor, số keyword).

2. Xử lý kết quả dry-run:

   | Output | Nghĩa | Làm gì |
   |---|---|---|
   | `Có bộ lỗi` + `items_N x0`, `banner_N x0`, `ic_on không có`... | Bộ trong Figma thiếu/trùng layer | Báo user stt + lỗi; designer sửa Figma rồi chạy lại. Không crawl tiếp các bộ còn lại khi chưa hỏi user. |
   | `thiếu N .pag, vd Animation Control Center/<stt>/...` | Thiếu file animation | User chép đủ 10 file `.pag` vào `Animation Control Center/<stt>/` |
   | `không đọc được subject/keyword`, `keyword rỗng` | Khung infomationN sai format | Designer sửa text `"subject": "...", "keyword": "a,b,c"` |
   | `Không thấy items_N cho stt: [...]` | stt không có trong Figma dưới "Link Animation" | Hỏi lại user stt |
   | `Folder đã tồn tại` | Bộ đã crawl rồi | Hỏi user có muốn cập nhật lại labelColor + keyword không → nếu có: `update --dry-run --only <stt>` rồi `update --only <stt>` |
   | `HTTP 403` | Token | Quay lại bước 1 |

3. Dry-run sạch → hỏi user xác nhận, rồi chạy thật (mỗi bộ mất vài chục giây, đặt timeout dài):

   ```bash
   PYTHONIOENCODING=utf-8 python tools/cc_data.py export --only <stt>
   ```

   Mỗi bộ xong được ghi ngay vào 3 file data. Bị dừng giữa chừng → tool in sẵn lệnh `--only` cho các bộ còn
   lại; sửa lỗi rồi chạy đúng lệnh đó.

4. Báo user:
   - Bảng kết quả cuối cùng của tool.
   - Dòng `Category chưa có icon` nếu có (quay lại bước 2 cho category đó, rồi `update --only <1 stt của category>`
     để điền icon vào data).
   - `git status --short` để user thấy folder bộ mới + 3 file data đã đổi. Không tự commit/push.
