<img src="viewer/icon/icon.png" width="96" alt="">

# BloodBlender

**The missing four-way bridge between humans, AI, [Blood](https://github.com/anomalyco/blood) and Blender.**

Link your AI to BloodBlender's own MCP server, and it writes the scene in Blood with the tools it finds there. The scene plays
at once in a live, ray traced window, and lands in Blender as ordinary, editable things. Change something in Blender or in the
window, and it changes everywhere.

![A flower of red metal petals and copper balls between four fire bowls, playing in BloodBlender's window](docs/bloom-window.png)

An AI wrote this scene over MCP, as Blood code: 290 objects, 1,300 embers and four fires. It plays here with no Blender
open, and becomes ordinary Blender objects as soon as one is linked.

## Why

An AI can write a scene in code, but code is hard to adjust by hand. A person can shape a scene in Blender, but an AI
only gets to look at it. BloodBlender puts both on one scene:

- **More control over the result, for both.** Every object, light, camera, modifier and keyframe stays a separate,
  editable thing. Nothing arrives as one finished block that you can only take or leave.
- **One standard format that works every way.** An AI links over MCP and animates with Blender's own objects,
  modifiers, nodes and keyframes. You open them in Blender like anything you made yourself, and the AI reads your
  changes back.
- **The AI gets what it needs.** The MCP server gives it a guide, every limit and all the parts to build with. It shows the AI
  the picture, and tells it in words what went wrong.
- **Code and scene are one.** An AI can write a whole scene in Blood. It plays at once, lands in Blender as things you can edit,
  and what you edit there is written back into the code.
- **Your hand wins.** What you changed stays, unless you ask the AI to change it.
- **One history.** Undo is the same undo in both windows, for your steps and for the AI's.

## Install

Windows, Blender 4.2 or later, and a graphics card with hardware ray tracing and Vulkan.

1. Get `BloodBlender.exe` from the [newest release](https://github.com/exodus941/BloodBlender/releases/latest) and start it.
2. It lists the Blenders it finds. Press **Install** beside yours. Close Blender first, and it is switched on for you.
3. In Blender's 3D view, open the sidebar, tab **Blood**, and press **Open preview**.
4. [Link your AI](#link-an-ai) over MCP. In Claude Code that is one line.

A short guide opens in both windows until you switch it off. It ticks off each step as you do it, and you can open it again
under Settings, App, or in Blender's tab **Blood**.

![Blender on the left and BloodBlender on the right, each with its guide](docs/both.png)

Or by hand, in Blender: Preferences, Add-ons, Install from Disk, `BloodBlender-addon.zip`. The program is inside it.

The program is not signed, so Windows may warn at the first start: More info, Run anyway.

### Its light

The light is traced by [Retina](https://github.com/BenGFly/retina) by BenGFly, live as in exports: glass throws shadows and
focuses light, metal mirrors flames and sparks, and the live window comes close to Cycles. BloodBlender fetches it once at its
first start, 48 MB, and shows a simpler light until it is there. An exported EXE has it inside.

## Link an AI

The AI does all its work through MCP. BloodBlender has two MCP servers, and any AI on this computer that speaks MCP can link to
one or both:

| Server | For | On while |
|---|---|---|
| `bloodblender-studio` | Writing a whole scene in Blood | BloodBlender is open, with Blender or without |
| `bloodblender` | Working in the scene you have open in Blender | The add-on is on |

The lines below are for Claude Code. In another AI, add the same address as an HTTP MCP server.

### To BloodBlender: an AI writes the scene

    claude mcp add --transport http bloodblender-studio http://127.0.0.1:9799/mcp

| Tool | Does |
|---|---|
| `kit` | The guide, every limit, and all there is to build with |
| `blender_parts` | Every modifier, constraint, node and kind of object of Blender 5.3, 717 in all, with their ranges and choices |
| `make` | Builds a scene from Blood code and plays it |
| `change` | Changes places in that code |
| `read_code` | The code as it is now, with what you changed in Blender at its end |
| `see` | Shows the AI the picture, at any frame |

Ask for something, and the AI writes it: objects, materials, lamps, HDRIs, cameras and keyframes, particles that glow and cool down,
fire, smoke and explosions. What only Blender draws, such as a modifier or a node tree, shows once Blender is linked.

- **It goes to Blender by itself** if Blender is linked, and when you link it. Each recipe gets a scene of its own, and nothing
  of yours is touched. After a restart the last one plays here again, and goes over when you press **Send to Blender**.
- **What you change in Blender goes back into the code:** things you move, add, remove or reshape, materials, nodes, modifiers,
  lamps, keyframes. It stays when the AI goes on with its code, unless you ask for it to go.
- **Mistakes come back in words.** Code that does not build, or that Blender would not take, changes nothing and tells the AI why.
- **The code runs in a closed box.** It can build a scene, and nothing else: no files, no web, no other programs.

Building the code takes [Blood](https://github.com/anomalyco/blood). Where it is not installed, BloodBlender fetches it once,
140 MB.

![The same flower in BloodBlender on the left and as ordinary objects in Blender on the right](docs/bloom-both.png)

The code of this one is in [`studio/examples/bloom.blood`](studio/examples/bloom.blood).

### To Blender: an AI works in your scene

    claude mcp add --transport http bloodblender http://127.0.0.1:9798/mcp

| Tool | Does |
|---|---|
| `read_scene` | Lists what is there, how it is animated, and what you changed by hand |
| `find_parts` | Lists the objects, modifiers and nodes of your Blender, with every setting and its range |
| `change` | Builds, sets and animates. All steps work or none do, and it is one step of undo |
| `camera_move` | Films with weight: says who holds the camera, writes the move as keyframes, and reports what that person could not do |
| `simulate` | Makes a mesh behave like cloth, snow, honey and so on, with measured numbers |
| `night_sky` | Gives the scene a night sky with its moonlight, or changes it |
| `see` | Shows the AI the ray traced picture you see |
| `undo` | Takes back the AI's last change |

Here the AI uses these tools only. For both, only programs on this computer can link, and the window shows the name of the AI.

![A lighthouse at dusk with a turning beam and a small fire](docs/ai.png)

Claude built this over the link, with these tools alone: rocks from geometry nodes, a sea, a beam that turns, a fire, a
crane shot, a film look and sound. Every part of it is an ordinary Blender thing.

## Use

| In the window | Does |
|---|---|
| Click a thing, drag its handles | Moves, rotates or scales it in Blender too. G, R, S and Ctrl Z work as in Blender |
| Drag, right drag, wheel | Turns, slides and zooms, for Blender's view or camera too |
| Blender / Both / BloodBlender | Sets who leads. The other one follows |
| Settings, View | Looks through Blender's 3D view, any camera, or a view of your own |
| Settings, View, EZS Smooth Motion | Doubles the frames of what moves, a few hundredths of a second late |
| Settings, Look | Gives it a film look: glow, grain, print colours. One tick puts the same look on Blender's own render |
| Settings, Frame | Sets the picture's size and shape, in Blender too. Blender's view marks the frame in red |
| Settings, Sky | Gives the scene a night: a moon, stars and clouds all round, and a lamp for the moonlight |
| Settings, Simulate | Makes the selected mesh cloth, jelly, snow, honey, fire and more, with sliders |
| Settings, Sound | Puts a sound at the playhead, or on every hit of what is selected, as strips on Blender's timeline |
| Settings, Cameras and Lights | Adds them in Blender. The one in use gets tabs with all its Blender settings |

**Grip** gives a camera move weight. Your camera's keyframes are the marks. Choose who holds it, from a shoulder to a
crane to a racing drone, and the move comes back as Blender keyframes. The marks are kept, so you can make another take or
go back. This is [BloodGrip](https://github.com/IchoTolotos/bloodgrip) by Pablo Thiermann.

**Simulate** leaves ordinary Blender things behind, so you can go on by hand. Cotton, silk, denim, rubber, stone, water,
honey, sea and hair are Blender's own simulations, with settings measured beside Bloodshot's. Fire, smoke, explosions,
rivers, jelly, snow, mud, sand, dust, shattering, lightning and frost are worked out by Bloodshot's solvers in the
background. Save the file first if you can: long results are kept in a folder `bloodblender` beside it.

![A fire and an explosion in BloodBlender's window, with the Simulate tab open](docs/window.png)

| | |
|---|---|
| ![A river running round stones](docs/river.png) | ![Two sheets of cloth and a head of hair](docs/cloth.png) |

A scene without lights gets a studio: a real sun and world in Blender, which says so. A notice shows when something
can only cross one way.

| Export | Gives |
|---|---|
| Picture | A PNG with 16 bits a colour, in Blender's size or up to 8K |
| Video | The timeline as H.264, H.265 or ProRes 422 HQ, with sound. Needs ffmpeg installed, or beside the program |
| Playable EXE | The scene with its timeline and cameras, in one file |
| Blood scene | The scene as Blood code, with its models in a GLB beside it |

Exports go to `Documents\BloodBlender`. Nothing there is written over.

Plasticity: connect its own bridge to Blender. Its meshes then arrive here too.

## Updates

At its start the program asks GitHub for a newer version, and sends nothing about you or your work. It downloads only
what changed, checks it against GitHub's checksum, and renews itself and the add-on. Switch it off under Settings, App.

## Limits

- Principled and Emission shaders with pictures plugged straight in show at once. Other materials are baked by a second
  Blender, unseen, a moment after you stop editing. Until then a plain version stands in. Baked materials do not animate.
- Clear coat and glass get one strength for each material.
- Cloth on a mesh of more than 5,000 faces is worked out on a simpler copy, which your full mesh follows. The Simulate
  tab tells you when that happens.
- Smoke and fire show here if they come from files, as this program's own do. Volumes made by nodes show only in Blender.
- The code of an AI cannot bring files. Its HDRIs are made of glows and studio panels. Pictures, HDRIs and fonts that are open in
  your Blender file it can use by name, once Blender is linked.
- A scene that an AI wrote has at most 20,000 objects, 20,000 particles in a swarm and 8 fires. `kit` has all its limits.
- Hair in the Simulate tab needs Blender 5.3 or later.
- Tested on NVIDIA cards only so far. Retina, which makes the light, needs one. On any other card, and in a view without
  perspective, an older and simpler light stands in.
- Sky strength, exposure and tone, under Settings, Look, belong to this window only.
- A `.blood` file holds one pose. Videos and EXEs hold the whole animation. EXEs are silent.
- RivaTuner's overlay is kept out, because it lost memory with every frame.

## Build

LLVM, Python 3.14 and Blood 0.0.30 on PATH, then `python tools\release.py`. The program and the add-on land in
`preview\release`. `tools\lift_ezs.py`, `tools\lift_bloodshot.py` and `tools\list_parts.py` take over what is new in EZS-Core,
Bloodshot and Blender.

## Credits

- [Blood](https://github.com/anomalyco/blood) by **Anomaly** (MIT): the language, its interface kit and its compiler.
- [Bloodshot](https://github.com/anomalyco/bloodshot) by **Anomaly** (MIT): the film looks of the Look tab, the
  instruments of the Sound tab, and the solvers and measured numbers of the Simulate tab.
- [bgpu](https://github.com/Joseluk/bgpu) by **José García** (MIT): the way to the graphics card.
- [Retina](https://github.com/BenGFly/retina) by **BenGFly** (MIT): the path tracer that makes the light, here with a quick mode
  for live pictures and with simulated smoke in its reflections. Parts of it are after Blender's Cycles (Apache 2.0, BSD). It
  cleans its pictures with [Open Image Denoise](https://www.openimagedenoise.org) by **Intel** (Apache 2.0).
- [BloodGrip](https://github.com/IchoTolotos/bloodgrip) by **Pablo Thiermann** (MIT): all camera moves of the Grip tab. Its
  motion comes from recordings by the TUM-VIE, comma2k19, Turbulence Dataset and Camera Shakify teams, credited in
  `vendor/bloodgrip/docs/recordings.md`.
- [EZS-Core](https://github.com/mhassan999/EZS-Core) by **mhassan999**, used with the author's permission: EZS Smooth
  Motion, which doubles the frames of what moves, run here on Vulkan. Its motion model is from
  [Practical-RIFE](https://github.com/hzwer/Practical-RIFE) by **hzwer** (MIT).
- [LLVM](https://llvm.org) (Apache 2.0 with LLVM exceptions): part of the tools that BloodBlender fetches to build Blood.
- FSR 3.1 by **AMD** (MIT), Tabler icons by **Paweł Kuna** (MIT).
- [Pixeloid Sans](https://ggbot.itch.io/pixeloid-font) by **The Pixeloid Project Authors** (SIL Open Font License 1.1), from the
  [release](https://github.com/ChewKeanHo/visuals-fonts-pixeloid) by **(Holloway) Chew, Kean Ho**: the letters of the red frame in
  Blender.

## Licence

AGPL-3.0, see `LICENSE`. An exported EXE contains this program, so it is under the AGPL too. Your models are not.

`vendor/bgpu` is bgpu at e347f0c (MIT), with the change in its `CHANGES.md`. Icons are Tabler (MIT). The letters of the
red frame are from Pixeloid Sans (OFL 1.1, `vendor/pixeloid/LICENSE.txt`). `viewer/fsr_shaders.blood` is AMD's FSR 3.1 upscaler (MIT,
`vendor/fsr3/LICENSE.txt`), made from FidelityFX SDK v1.1.4 by `vendor/fsr3/build.py`.
