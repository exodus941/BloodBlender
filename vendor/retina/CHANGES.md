# What BloodBlender changed in Retina

Retina by BenGFly, https://github.com/BenGFly/retina at 0cde6c6, under the MIT licence (`LICENSE`), with the notices in
`THIRD_PARTY.md`. Only `src`, `shaders` and what builds them are here. `bloodblender.patch` has all of our changes.

- `src/bloodblender/main.blood` is new: a program that takes a scene from shared memory and puts its light back there.
- `limpia.blood`: a second, quick denoiser beside the careful one, and a choice between them for each picture.
- `revelado.comp`, `revela.blood`: light in four bytes a pixel. `render.blood`, `fotograma.blood`: no reveal where nobody reads it.
- `volumen.glsl`, `luz_directa.glsl`, `trazador.comp`, `comun.glsl`: smoke and flames from a simulation, as cells in a box, in
  reflections, behind glass and in the way of light. With `lamparas_blender.glsl`: what shines sees the flames, and what is
  dull gets the lamp that stands for them, so no bounce counts a fire twice.
- `carga.blood`: the materials of a mesh's triangles can change while it is open.
- `c_api.blood`, `crudos.blood`: the clean light, the times and the haste, for the comparison that came before all this.
