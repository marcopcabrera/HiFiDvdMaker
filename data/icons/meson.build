application_id = 'io.github.marcopcabrera.HiFiDvdMaker'

scalable_dir = 'hicolor' / 'scalable' / 'apps'

# 1. Icono principal a color
install_data(
  scalable_dir / ('@0@.svg').format(application_id),
  install_dir: get_option('datadir') / 'icons' / scalable_dir
)

# 2. Icono simbólico (también en scalable/apps para compatibilidad 100% con hicolor)
install_data(
  'hicolor' / 'symbolic' / 'apps' / ('@0@-symbolic.svg').format(application_id),
  install_dir: get_option('datadir') / 'icons' / scalable_dir
)