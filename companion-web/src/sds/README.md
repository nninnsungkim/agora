# Figma Simple Design System

Agora uses the generated CSS variables and the Button, Input and Text
styles from [Figma SDS](https://github.com/figma/sds/tree/05525f75192a3aa5d5690c5e41277ebd19d2efe1).
The upstream project is a private npm workspace, so the MIT-licensed CSS
is pinned under `vendor/` with its original license.

`primitives.jsx` maps Agora's existing forms, native controls and layouts
onto the SDS styles. `sds.css` sets Agora's light palette, Pretendard and
readable wrapping for English and Korean. The family shell, planning UI,
live coach shadow root, parent account and workbench use the same tokens.
Retain upstream license notices in exported distributions.
