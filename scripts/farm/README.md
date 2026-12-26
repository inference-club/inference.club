# Farm

Workflows that put every machine to work on one piece.

- `talking_machines.py`: your computers gossip about each other in a short
  film. The chat model writes the scene from what each machine really runs,
  the image model draws them, the voice models speak, and the video model
  makes them say it. About a minute and a half of video-model time per line.

```bash
scripts/farm/talking_machines.py -I homelab
scripts/farm/talking_machines.py -I homelab --setup fleet-setup.json --topic "who used all the memory?"
```

`--setup` takes the file saved from the map ("Save setup file"), so the cast
looks like your machines. Each run gets its own folder; run it again with
`--folder` to carry on, or delete one file to make that piece again.

Instances are the CLI's saved ones, as for `scripts/batch`.
