# Copyright (C) 2022 Tharles de Sousa Andrade | LAPIG - UFG
# SPDX-License-Identifier: MIT


def classFactory(iface):
    from .qgis_fgi_plugin import QGISFGIPlugin

    return QGISFGIPlugin(iface)
