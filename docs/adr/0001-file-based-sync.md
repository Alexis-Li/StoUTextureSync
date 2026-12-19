# Use source images to update existing UE Textures

Painter owns layer composition, channel packing and image encoding. The plug-in
uses Painter's supported export API and the selected preset. It publishes the
resulting images to the local import sources of existing UE Textures. The
user owns first import and material connections. This keeps the existing
materials and avoids a second implementation of Painter's export pipeline.

Each Texture Set can use its own naming mode. For body parts, a Painter UV
Tile maps to a named source image and an independent ordinary UE Texture.
Clothing can use separate Texture Sets.

Validate a batch before publishing it. Each replacement must be complete.
UE can observe the files one at a time. A failure after any replacement
pauses automatic work and requires a new [Full sync](../../CONTEXT.md).
[DEC-01](0002-route-a-auto-reimport.md) defines how UE sees the files.
