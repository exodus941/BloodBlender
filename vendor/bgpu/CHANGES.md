# Changes to bgpu here

bgpu at e347f0c, with one change:

- `pkg/bnaga/spv`: a type that no buffer holds gets no layout. Vulkan forbids one (VUID-StandaloneSpirv-None-10684).
