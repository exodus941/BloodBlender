# Where the motion comes from

Every step, breath and tremor of a carried camera, the shake of a car and the drift of a drone is a recording.
The first three loops are in `src/recordings.blood`, the other two in `src/rides.blood`:

| Loop | Source | Licence |
|---|---|---|
| Standing | `The Closeup` and `The Wedding`, camera motion tracked from film shots, [Camera Shakify](https://github.com/EatTheFuture/camera_shakify) by Ian Hubert and Nathan Vegdahl | CC0 |
| Walking | [TUM-VIE](https://cvg.cit.tum.de/data/datasets/visual-inertial-event-dataset), sensors on a camera rig held in the hands along corridors, 200 readings a second | CC BY 4.0 |
| Running | TUM-VIE, `running-easy` and `running-hard`, the same rig at a run | CC BY 4.0 |
| Street | [comma2k19](https://github.com/commaai/comma2k19), sensors on the windscreen of a car at 13 to 16 m/s | MIT |
| Hover | [Turbulence Dataset](https://zenodo.org/records/17988010), the flight log of a camera drone hovering in light wind | CC BY 4.0 |

TUM-VIE: S. Klenk, J. Chui, N. Demmel, D. Cremers, *TUM-VIE: The TUM Stereo Visual-Inertial Event Dataset*,
IROS 2021. Changed here: straight stretches cut out, position worked out from the accelerometer, everything
slower than 0.4 Hz removed, joined on matching feet and stored at 40 readings a second.

comma2k19: H. Schafer, E. Santana, A. Haden, R. Biasini, *A Commute in Data: The comma2k19 Dataset*, 2018. Changed
here in the same way, from 0.5 Hz. The hover keeps only what is slower than two seconds and quicker than a minute.

## What is measured and what is not

### In the hand

- **Measured:** the shape of every step, how unequal steps are, how position and turning go together, and how
  far a loose hand (`manner = .Rough`) turns the camera. Two tracked shots that are not in the loops check
  the sizes: Camera Shakify's run turns 0.94, 1.11 and 0.90 times as far as the running loop in pan, tilt and roll.
- **Speed:** the walks were recorded at 1.5 to 1.8 m/s and the runs at a mean of 4.0 to 4.5 m/s, worked out from the
  sensors, the stereo pictures and the motion capture at both ends. Slower shots turn the camera less: with the 0.35th
  power of the speed at a walk and the square root at a run, which is how published recordings of the trunk grow.
- **Measured on four shots:** how much steadier the ordinary hand walks. Turning from Camera Shakify's walk; the nod
  on each step also from three calm walks tracked in *The Tunnel* (2011) and an Al Jazeera report. Their lenses had to be guessed.
- **Judged:** how much steadier it runs, how much looser `.Rough` stands, being out of breath after a run, what a
  heavier camera changes, and the blend from a walk to a run. The feet follow the ground covered, so the loops play
  faster or slower than they were shot.
- **Modelled, not recorded:** how the camera gives when the move starts, stops and turns, and the slow drift of
  the walker off a perfect line.

### On everything else

| Support | Compared with | What that settled |
|---|---|---|
| `.Vehicle` | Four hours in two cars (comma2k19), checked against three more on asphalt and cobbles ([PVS](https://www.kaggle.com/datasets/jefmenegazzo/pvs-passive-vehicular-sensors-datasets)) | The shake is the recording. It nods 0.16° for each m/s² of braking and leans 0.25° for each m/s² in a corner |
| `.Drone` | Flight logs of a DJI Phantom 4 Pro, twelve hovers and a Freefly Astro with its gimbal's own log, and the sea horizon in one 4K video | The lens stays level: it shook by less than 0.02° while the craft tipped by 30°, and once the horizon crept by 0.15° in three seconds. Hovering, it drifts 4 to 6 cm. After braking hard it slides back by up to 40 cm |
| `.Fpv` | Two racing drones' logs | It banks as far as the turn takes, 5 to 6° for each m/s², and needs about a second to roll from one side to the other: 1.2 s in the middle of 18 real reversals |
| `.Gimbal` | 980 walks through houses from [RealEstate10K](https://google.github.io/realestate10k/), mostly on gimbals as far as the pictures show | The gimbal takes the turning and a good part of the bounce. The sideways sway of the walker stays |
| `.Stabilizer` | *Wide Open* (2016), one five-minute take with a credited Steadicam operator, tracked from the picture | A Steadicam floats two to three times as much as a gimbal, slowly, in every direction. The default keeps to the calm half of the take, about 1.6 times a gimbal; `breath = 1.6` gives all of it |
| `.Head` | A basketball camera operator's pans, 2016 | Real pans peak at 28° a second as a rule and 65 at most, inside the limits here |

- **Guessed on the way:** the lens of the Steadicam take, so its sizes may be a quarter off. RealEstate10K has no
  metres, so its sizes were taken against the walking speed.
- **Low mode and Trinity:** no measured motion of either was found. Low mode floats like the Steadicam above and trails
  a little more, because the camera hangs further from the gimbal. The Trinity takes position and pan from the
  Steadicam, whose arm and hand it has, and tilt and roll from the gimbal, whose motors it has.
  The lens heights of both Steadicams follow Jerry Holway's
  [guide to the Steadicam Ultra](https://static1.squarespace.com/static/58667530440243e45d7da423/t/58669efd2e69cfb1675d495b/1483120383173/guide_to_ultra.pdf):
  1.09 to 2.20 m the usual way up, 0.33 to 1.21 m in low mode, 0.70 m of lift in the arm (0.81 m in others). ARRI and its
  dealers state 30 kg of payload and [180° of roll a second](https://www.foma-systems.com/products/arri-trinity-2/) for the
  Trinity 2, but no lens heights. Its 0.10 to 2.35 m are worked out from the arm and the post.
- **Judged:** `.Dolly`, `.Slider`, `.Pedestal`, `.Jib`, `.Crane` and `.ArmCar`. No measured recording of one was found.
  The arm car rides on the recorded street; how much of it gets through the arm and the head is a guess. Its 4.3 m and
  72° a second lie within what rental houses state: 3.7 to 4.6 m, and 5 to 8 seconds for a whole turn. The
  arms at least swing as far as a mass on a spring at their own pitch would. Also judged: how a racing
  drone buzzes, how far its aim follows the craft, and all speed limits.
- **The operator you can draw:** the walk and run in `bloodshot/strides.blood` are not a recording. Ichor,
  an animation library for Blood, performed them at seven speeds with NVIDIA's Kimodo on top, and each is the mean of
  several strides. The feet land where the recorded steps do.
- **Not shipped:** only the five loops above are in the repository. Everything else was measured, not copied.
