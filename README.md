# BloodBlender

A ray traced preview in a window beside Blender, with exports. Written in Blood.

## Use

1. In Blender: Preferences, Add-ons, Install from Disk, `BloodBlender-addon.zip`. The program is inside it.
2. In the 3D view's sidebar, tab Blood: **Open preview**. It opens beside Blender the first time, and after that where you last had it.

Plasticity: connect its own bridge to Blender. Its meshes then arrive here too.

| In the preview | Does |
|---|---|
| Drag, right drag, wheel | Turn, slide, zoom. This takes the view over from Blender |
| Settings, Look through | Blender's 3D view, any camera in the file, or a view of your own |
| Settings, Quality | How large it draws before it enlarges the picture: half, two thirds, or all |
| Settings, Upscaler | How it enlarges: AMD's FSR 3, or its own way. An EXE keeps the choice |

| Click a thing, drag its handles | Moves, rotates or scales it in Blender too. G, R, S and Ctrl Z work as in Blender |
| Blender / Both / BloodBlender | Who leads. The other one follows |
| Settings, Look through | Free is this window's own view. 3D view and Camera are shared: a drag turns or moves them in Blender |
| Settings, Lights | Adds a point, sun, spot or area light, or the studio, in Blender. The selected light has all its settings here |
| Settings, Frame | The picture's size and shape, in Blender too. Blender's view marks the frame in red |

A scene without lights gets a studio when the window links: a real sun and world in Blender, which says so.
There is one history, Blender's: undo in either window is the same undo.

## AI

While the add-on is on, an AI on this computer can link over MCP:

    claude mcp add --transport http bloodblender http://127.0.0.1:9798/mcp

It builds with Blender's own objects, modifiers, nodes and keyframes. It cannot run code or open files. Each change is
one step of undo. What you changed by hand stays, unless you ask for it. The window names the AI that is linked.

| Export | Gives |
|---|---|
| Picture | A PNG of what is shown, 16 bits a colour, in Blender's size or up to 8K |
| Video | The timeline as H.264, H.265 or ProRes 422 HQ. Needs ffmpeg installed, or beside the program |
| Playable EXE | The scene with its timeline and cameras, in one file |
| Blood scene | The scene as code, with its models in a GLB beside it |

Exports go to `Documents\BloodBlender`. Nothing there is written over. "Blender's active camera" follows
cuts made with timeline markers.

An EXE enlarges a smaller picture and draws pictures in between by itself, as much as the card needs.

## Limits

- Materials: Principled and Emission shaders with pictures plugged straight in show at once. Anything else, such as
  MaterialWorks, is baked by a second Blender, unseen, once you pause. Until then a plain version stands in.
  Clear coat and glass get one strength for each material. Baked materials do not animate.
- Videos have the sound of the timeline: sequencer strips and speakers. EXEs are silent.
- A `.glb` or `.blood` file holds one pose.
- Needs a graphics card with hardware ray tracing and Vulkan.
- RivaTuner's overlay does not show on it. The overlay lost memory with every frame, so it is kept out.

## Build

LLVM and Blood 0.0.28 on PATH, then:

    blood build bloodblender.main --release -o BloodBlender.exe
    python viewer\icon\stamp.py BloodBlender.exe
    BloodBlender.exe --windowed blender\bloodblender\BloodBlender.exe

Then zip `blender\bloodblender` for the add-on.

## Licence

AGPL-3.0, see `LICENSE`. An exported EXE contains this program, so it is under the AGPL too. Your models are not.

`vendor/bgpu` is bgpu at e347f0c (MIT), with the change in its `CHANGES.md`. Icons are Tabler (MIT). The letters of the red frame are Five-Pixel-Font (public domain).
`viewer/fsr_shaders.blood` is AMD's FSR 3.1 upscaler (MIT, `vendor/fsr3/LICENSE.txt`), made from FidelityFX SDK v1.1.4
by `vendor/fsr3/build.py`.
