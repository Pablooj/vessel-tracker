# vessel-tracker

Python prototype for live AIS vessel positions over an OpenStreetMap coastline. The renderer produces an 800×480 high-contrast image for an e-ink display, suitable for conversion to a 1-bit image.

OpenAIS itself is a self-hosted PostGIS pipeline. This prototype talks to the same *kind* of open AIS feed without standing up Docker:

- **Open Waters AIS** (default): global live WebSocket, no API key for personal use
- **Kystverket** (Norwegian Coast Guard TCP): the feed OpenAIS uses in its quick start. Optional extra: `pip install pyais` (needs a C compiler on this Python 3.8 setup)

## Setup

```powershell
cd "$env:USERPROFILE\vessel-tracker"
& "$env:USERPROFILE\anaconda3\python.exe" -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m vessel_tracker
```

If OpenSSL/numpy DLL errors appear, use the helper (it puts Anaconda's `Library\bin` on PATH):

```powershell
.\run.ps1
.\run.ps1 --demo
.\run.ps1 --save preview.png
```

With the default Open Waters source, `--save` fetches a one-time HTTP snapshot of vessels instead of opening a live stream. The interactive display continues to use the live AIS stream.

Demo mode (no live feed):

```powershell
python -m vessel_tracker --demo
```

## Configure

Edit `config.yaml`:

- `map.width_km` — map width; height is derived from the display aspect ratio
- `map.center_lat` / `map.center_lon` — reference position (default: Vigo)
- `map.anchor_x_fraction` — horizontal position of the reference point within the map (0 = left, 1 = right)
- `display.vessel_types` — vessel categories to show (for example, `[cargo]`); use `[]` to show all
- Moving vessels use a small, heading-oriented ship silhouette with a pointed bow, straight sides, and flat stern; vessels at or below 0.5 knots use a small dot inside an outlined circle
- Vessel callouts show the vessel name in bold, followed by type, speed, and destination; recognized AIS port codes are expanded to city names, with unrecognized destinations shown as received
- Callouts use two distance tiers: labels in dense clusters are automatically split between the closer tier and a farther tier, with most labels kept closer. Placement avoids overlaps and strongly prefers label boxes that sit over the largest mainland land area rather than islands or water.
- `ais.source` — `openwaters` or `kystverket`
- `display.eink` — render an 800×480, 8-bit grayscale PNG with the TRMNL tones: land gray-55 (`#AAAAAA`), sea white (`#FFFFFF`), ships and general text black (`#000000`), and label backgrounds gray-30 (`#555555`). Label text is white for contrast. Pillow draws crisp, non-antialiased text and saves an optimized PNG; SenseCraft handles final quantization.
OSM coastline ways (`natural=coastline`) are cached under `.cache/coastline` and used to render the land shading. The current map extent's coastline snapshot is bundled under `assets/coastline` so scheduled renders can still work when Overpass is unavailable. Attribution: © OpenStreetMap contributors.

## Publish a live-updating webpage

The GitHub Actions workflow in `.github/workflows/publish-vessel-map.yml` renders the map and deploys it to GitHub Pages over HTTPS. Its schedule is managed by [cron-job.org](https://cron-job.org/), which starts the workflow through GitHub's API. The 800×480 map includes its latest update time in the top-left corner, and the page at `site/index.html` refreshes the image in the browser once per minute.

To publish it:

1. Push this project to a GitHub repository. Do not commit `.venv`, `.cache`, or credentials.
2. In the repository settings, open **Pages** and set the build and deployment source to **GitHub Actions**.
3. Create a fine-grained personal access token for this repository with **Actions: Read and write** permission. Configure it as a private/secret header value in cron-job.org; do not put it in the request URL or body.
4. Create a cron-job.org job with the desired schedule and configure this request:
   - **URL:** `https://api.github.com/repos/OWNER/REPO/actions/workflows/publish-vessel-map.yml/dispatches` (replace `OWNER/REPO` with the GitHub repository)
   - **Method:** `POST`
   - **Headers:** `Accept: application/vnd.github+json`, `Authorization: Bearer YOUR_TOKEN`, and `Content-Type: application/json`
   - **Body:** `{"ref":"main"}`
5. To test it, trigger the cron-job.org job once and confirm **Publish vessel map** starts in the repository's **Actions** tab. You can also start it there with **Run workflow**.
6. Open **Settings → Pages** to find the published webpage URL.

The workflow caches coastline data between runs and requests the public Open Waters AIS snapshot; no AIS API secrets are required. The GitHub token is only needed by cron-job.org to dispatch the workflow.
