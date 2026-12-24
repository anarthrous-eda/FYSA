# The shader is FYPA's (github.com/anarthrous-eda/FYPA) fypa/viewer/backdrop.py at commit
# 3f5fcfc without its edit grid, itself from FYTA. AGPL-3.0-or-later; see NOTICE.
"""The board view's shaded, dotted background, in the theme's colours."""
from __future__ import annotations

from fysa.viewer.fypa_copies.theme import current_colour_scheme, current_theme_mode

# One triangle that covers the view, made from the vertex number alone.
_VERT = """
#version 330 core
out vec2 v_uv;
void main() {
    v_uv = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(v_uv * 2. - 1., 0., 1.);
}
"""
_FRAG = """
#version 330 core
in vec2 v_uv;
uniform vec2 viewport;
uniform bool light;
uniform bool blue;
out vec4 frag_color;

void main() {
    vec2 uv = vec2(v_uv.x, 1. - v_uv.y);
    float d = length((uv - vec2(.45, .42)) / vec2(.55, .58)) * .70710678;
    vec3 a = vec3(57,59,62);
    vec3 b = vec3(37,39,41);
    vec3 c = vec3(21,22,24);
    vec3 ink = vec3(190);
    if (light) {
        a = vec3(253);
        b = vec3(239,240,241);
        c = vec3(220,222,225);
        ink = vec3(50,79,129);
    }
    if (blue) { a += vec3(-9,-4,0); b += vec3(-10,-4,3); c += vec3(-7,-3,2); }
    vec3 colour = mix(mix(a,b,min(d/.44, 1.)),c,clamp((d-.44)/.4,0.,1.));
    float r = length(mod(uv * viewport, 22.) - 11.);
    float dotAlpha = (light ? .125 : .0784) * (1. - smoothstep(.65,1.45,r));
    colour = mix(colour, ink, dotAlpha);
    // Break up eight-bit bands in the long, shallow gradient.
    float noise = fract(52.982 * fract(dot(gl_FragCoord.xy, vec2(.06711,.00584))));
    frag_color = vec4((colour + noise - .5) / 255., 1.);
}
"""


def link_program(GL, vert: str, frag: str) -> int:
    def compile_(src: str, kind) -> int:
        sh = GL.glCreateShader(kind)
        GL.glShaderSource(sh, src)
        GL.glCompileShader(sh)
        if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
            raise RuntimeError(GL.glGetShaderInfoLog(sh).decode(errors="replace"))
        return sh
    prog = GL.glCreateProgram()
    GL.glAttachShader(prog, compile_(vert, GL.GL_VERTEX_SHADER))
    GL.glAttachShader(prog, compile_(frag, GL.GL_FRAGMENT_SHADER))
    GL.glLinkProgram(prog)
    if not GL.glGetProgramiv(prog, GL.GL_LINK_STATUS):
        raise RuntimeError(GL.glGetProgramInfoLog(prog).decode(errors="replace"))
    return prog


class Backdrop:
    """Draws the background before anything else in the frame."""

    def __init__(self) -> None:
        self._prog = 0
        self._vao = 0
        self._uni: dict[str, int] = {}

    def init_gl(self, GL) -> None:
        self._prog = link_program(GL, _VERT, _FRAG)
        self._uni = {u: GL.glGetUniformLocation(self._prog, u)
                     for u in ("viewport", "light", "blue")}
        self._vao = int(GL.glGenVertexArrays(1))

    def draw(self, GL, width: int, height: int) -> None:
        """*width* and *height* in logical pixels, so the dots keep their size."""
        GL.glDisable(GL.GL_BLEND)
        GL.glUseProgram(self._prog)
        GL.glUniform2f(self._uni["viewport"], width, height)
        GL.glUniform1i(self._uni["light"], int(current_theme_mode() == "light"))
        GL.glUniform1i(self._uni["blue"], int(current_colour_scheme() == "blue"))
        GL.glBindVertexArray(self._vao)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        GL.glBindVertexArray(0)
