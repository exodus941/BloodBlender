# BloodBlender

A live link from Blender to a ray traced window written in Blood.

## Use

1. Install the add-on once: in Blender, Preferences, Add-ons, Install from Disk, `BloodBlender-addon.zip`.
2. Start `BloodBlender.exe`. Blender connects by itself, in either order, and reconnects.

Plasticity: connect its own bridge to Blender. Its meshes then arrive here too.

| In the window | Does |
|---|---|
| Drag | Turn |
| Right drag, or Shift and drag | Slide |
| Wheel | Zoom |
| Click | Pick a part |
| Flag it | Adds the part to the text `BloodBlender flags` in Blender |
| Fetch it | Brings Blender's timeline over, with its markers as buttons |
| Space | Play or pause the timeline |
| Esc | Hide or show the panel |

Saved files go to `Documents\BloodBlender`. Nothing there is written over.

- `.blood + GLB`: the scene as Blood code, with its models beside it.
- `EXE`: this program with the scene inside.

## Limits

- Materials: the Principled and Emission shaders, with image textures plugged straight in. Other nodes need baking.
- A timeline plays in the window and in an EXE. A `.glb` or `.blood` file holds one pose.
- A `.glb` keeps no lights. The `.blood` file does.
- Needs a graphics card with hardware ray tracing and Vulkan.

## Build

LLVM and Blood 0.0.27 on PATH, then:

    blood build bloodblender.main --release -o BloodBlender.exe

## Licence

AGPL-3.0, see `LICENSE`. An exported EXE contains this program, so it is under the AGPL too. Your models are not.

`vendor/bgpu` is bgpu at e347f0c (MIT). Icons are Tabler (MIT).
