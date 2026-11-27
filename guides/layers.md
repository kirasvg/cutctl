# Layers

Studio draws layers in list order, using `at` coordinates normalized to the
canvas. The top left is `[0, 0]`. Text `size` is relative to canvas height and
`fit` is relative to canvas width. Use `studio catalog` for the current layer
names and parameters, and `studio schema` for the machine-readable schema.

In the [first-cut example](../examples/README.md), a text layer sits above a
moving shape. A value such as `{"from": [0.30, 0.59], "to": [0.69, 0.59],
"over": 37}` moves a layer's `at` position over the indicated shot frames.
Review frames between the endpoints before rendering the full edit.

Use the [motion graphics guide](motion-graphics.md) to import a transparent
overlay as a `video` layer.
