# Changes to bgpu here

bgpu at e347f0c, with two changes:

- `pkg/bnaga/spv`: a type that no buffer holds gets no layout. Vulkan forbids one (VUID-StandaloneSpirv-None-10684).
- `pkg/bgpu-vk/loader.blood`: `Lookup` keeps its own copy of a missing function's name. Blood 0.0.29 and later refuse
  the borrowed one.
