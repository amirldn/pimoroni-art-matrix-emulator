# Builds the real PicoVector rasteriser + its MicroPython bindings into the
# MicroPython *unix* port, mirroring what the Art Matrix firmware links:
#   vendor/artmatrix/board/usermodules.cmake       (PV_DUAL_CORE OFF, PV_PICO3D ON)
#   vendor/picovector-micropython/picovector_micropython.cmake  (PV_MP_SOURCES)
#   vendor/picovector-micropython/picovector/picovector.cmake  (core SOURCES)
# Differences from the device build, all forced by the host:
#   - no PICO=1 / hardware_interp (portable C++ paths, PV_HARDWARE_INTERP=OFF,
#     the same as Pimoroni's WebAssembly simulator build)
#   - host -O2 instead of the firmware's arm -O2 + loop flags

# absolute, so objects land inside $(BUILD) rather than escaping it via ../
PV_MP := $(abspath $(USERMOD_DIR)/../../../vendor/picovector-micropython)
PV := $(PV_MP)/picovector

PV_CORE_CXX := picovector.cpp rasteriser.cpp picovector_working_buffer.cpp \
  shape.cpp font.cpp font_parse.cpp gif_parse.cpp pixel_font.cpp image.cpp \
  blit.cpp brush.cpp color.cpp primitive.cpp \
  algorithms/geometry.cpp algorithms/dda.cpp tween/easing.cpp tween/tween.cpp \
  brushes/pattern.cpp brushes/color.cpp brushes/transparent.cpp brushes/image.cpp \
  brushes/gradient.cpp brushes/fractal.cpp brushes/pixelate.cpp brushes/blur.cpp \
  brushes/brightness.cpp filters/blur.cpp filters/bloom.cpp filters/edgeglow.cpp \
  filters/wave.cpp filters/zoom.cpp brushes/dither.cpp brushes/monochrome.cpp \
  brushes/invert.cpp brushes/threshold.cpp brushes/saturation.cpp \
  brushes/contrast.cpp brushes/duotone.cpp brushes/crt.cpp brushes/grid.cpp \
  brushes/vignette.cpp brushes/noise.cpp brushes/glitch.cpp brushes/oilpaint.cpp \
  brushes/palette_dither.cpp brushes/phosphor.cpp brushes/nightvision.cpp \
  brushes/chromatic.cpp \
  pico3d_raster_int_templated.cpp pico3d_draw.cpp

PV_MP_CXX := generated/vec2.cpp generated/rect.cpp generated/mat3.cpp \
  generated/color.cpp generated/brush.cpp generated/shape.cpp generated/palette.cpp \
  generated/image.cpp generated/spritesheet.cpp generated/vector_font.cpp \
  generated/pixel_font.cpp generated/algorithm.cpp generated/tween.cpp \
  generated/pv_metrics_names.cpp \
  runtime/pv_support.cpp runtime/pv_metrics.cpp \
  native/color_native.cpp native/font_native.cpp native/pixel_font_native.cpp \
  native/palette_native.cpp native/image_native.cpp native/spritesheet_native.cpp \
  native/tween_native.cpp native/algorithm_native.cpp native/image_png.cpp \
  native/image_jpeg.cpp native/image_gif.cpp \
  generated/vec3.cpp generated/mat4.cpp generated/mesh.cpp generated/material.cpp \
  generated/light.cpp generated/surface.cpp generated/scene.cpp \
  generated/engine.cpp native/pico3d_native.cpp

# Module tables (scanned for qstrs / MP_REGISTER_MODULE)
SRC_USERMOD_C += $(PV_MP)/generated/picovector_bindings.c \
                 $(PV_MP)/generated/pico3d_bindings.c
SRC_USERMOD_CXX += $(addprefix $(PV_MP)/,$(PV_MP_CXX))

# The core and decoders define no qstrs: compile without qstr scanning
SRC_USERMOD_LIB_CXX += $(addprefix $(PV)/,$(PV_CORE_CXX)) \
  $(PV)/lib/pngdec/PNGdec.cpp $(PV)/lib/jpegdec/JPEGDEC.cpp
SRC_USERMOD_LIB_C += $(PV)/lib/qrcodegen/qrcodegen.c \
  $(addprefix $(PV)/lib/pngdec/,adler32.c crc32.c infback.c inffast.c inflate.c inftrees.c zutil.c)

PV_INC := -I$(PV_MP) -I$(PV_MP)/generated -I$(PV_MP)/runtime -I$(PV) \
  -I$(PV)/lib/pngdec -I$(PV)/lib/jpegdec
PV_DEFS := -DPV_WORKING_BUFFER_SIZE=76800 -DPV_PICO3D=1

CFLAGS_USERMOD += $(PV_INC) $(PV_DEFS) -Wno-error -Wno-unused-variable \
  -Wno-unused-function -Wno-missing-prototypes -Wno-sign-compare
CXXFLAGS_USERMOD += $(PV_INC) $(PV_DEFS) -std=c++17 -O2 -Wno-error \
  -Wno-unused-variable -Wno-unknown-pragmas -Wno-missing-field-initializers
LDFLAGS_USERMOD += -lstdc++
