"""Build local, opt-in Lightroom review selectors and Resolve markers. No host or media changes."""
import argparse
import csv
import json
import hashlib
from pathlib import Path
from sequence import check, save_json


def quoted(s):
    return '"'+''.join('\\%03d'%x for x in str(s).encode('utf8'))+'"'


def sidecars(folder):
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ('.xmp','.acr')}


def lightroom(meta,out):
    folder=Path(meta['folder']).resolve()
    keys=meta['keys']
    files=meta['key_files']
    paths=[(folder/name).resolve() for name in files]
    check(len(keys)==len(files) and all(p.is_file() and p.parent==folder for p in paths),"Photo set moved or incomplete")
    save_json(out/'sidecars.json',sidecars(folder))
    with (out/'candidates.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['source_frame','candidate_file'])
        w.writerows(zip(keys,files))
    plugin=out/'ReviewFrames.lrplugin'
    plugin.mkdir()
    (plugin/'Info.lua').write_text('''return {
  LrSdkVersion = 6.0,
  LrSdkMinimumVersion = 6.0,
  LrToolkitIdentifier = "local.rawtimelapse.reviewframes",
  LrPluginName = "RAW Timelapse Review",
  LrLibraryMenuItems = { { title = "Select review frames", file = "Select.lua" } }
}
''',encoding='utf8')
    (plugin/'Select.lua').write_text('''local photos = {'''+','.join(map(quoted,paths))+'''}
local App = import "LrApplication"
local Dialogs = import "LrDialogs"
local Tasks = import "LrTasks"
Tasks.startAsyncTask(function()
    local cat = App.activeCatalog()
    local selected = {}
    for _,p in ipairs(photos) do
        local photo = cat:findPhotoByPath(p)
        if not photo then
            Dialogs.message("No selection changed", "Open the complete source in Library first. Missing " .. p)
            return
        end
        table.insert(selected,photo)
    end
    cat:setSelectedPhotos(selected[1],selected)
    local actual = cat:getTargetPhotos()
    local seen = {}
    for _,photo in ipairs(actual) do seen[photo:getRawMetadata("path")] = true end
    for _,p in ipairs(photos) do
        if not seen[p] then
            Dialogs.message("Selection incomplete", "Check the active folder and filters.")
            return
        end
    end
    if #actual ~= #photos then Dialogs.message("Check selection", "Unexpected number of photos.") end
end)
''',encoding='utf8')
    print(f"{len(keys)} photo candidates. Selection only, no ratings or metadata writes.")


def resolve(meta,out):
    n,rate=meta['count'],meta['fps']
    entries={k:"Review" for k in meta['keys']}
    if meta.get('tail'):
        tail=meta['tail']
        entries[tail['frame']]="Tail "+tail["area"]
    for e in meta['top']:
        entries[e['frame']]=e['kind']+" "+e['area']
    check(all(type(k) is int and 0<=k<n for k in entries),"Marker outside timeline")
    with (out/'markers.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['timeline_offset_frames','seconds','reason'])
        w.writerows((k,round(k/rate,6),reason) for k,reason in sorted(entries.items()))
    rows=','.join('{'+str(k)+','+quoted(reason)+'}' for k,reason in sorted(entries.items()))
    script='''-- For a matching timeline copy only. First run lists the planned positions.
local apply = false
local expectedTimeline = ""
local marks = {'''+rows+'''}
local app = resolve or bmd.scriptapp("Resolve")
assert(app, "Resolve unavailable")
local project = assert(app:GetProjectManager():GetCurrentProject(), "Open a project")
local tl = assert(project:GetCurrentTimeline(), "Open the review timeline")
local fps = tonumber(tl:GetSetting("timelineFrameRate") or project:GetSetting("timelineFrameRate"))
assert(fps and math.abs(fps - '''+str(rate)+''') < 0.001, "FPS mismatch")
assert(tl:GetEndFrame() - tl:GetStartFrame() == '''+str(n)+''', "Timeline length mismatch")
if apply then assert(expectedTimeline ~= "" and tl:GetName() == expectedTimeline, "Timeline name mismatch") end
local existing = tl:GetMarkers() or {}
for _,item in ipairs(marks) do
    local offset,label = item[1],item[2]
    if not existing[offset] then
        if apply then
            assert(tl:AddMarker(offset, label == "Review" and "Blue" or "Yellow", "TL " .. label, "Review frame " .. offset, 1), "Marker refused")
        else
            print(tl:GetName(),offset,label)
        end
    end
end
'''
    (out/'ReviewMarkers.lua').write_text(script,encoding='utf8')
    print(f"{len(entries)} review markers, dry run by default.")


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('review',type=Path)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    d=json.loads((a.review/'review.json').read_text(encoding='utf8'))
    check('folder' in d or 'fps' in d,"Use a camera folder or finished movie. A linear proxy alone has no source or timeline identity.")
    a.out.mkdir(exist_ok=False,parents=True)
    (lightroom if 'folder' in d else resolve)(d,a.out)
