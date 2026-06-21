# -*- coding: utf-8 -*-
from __future__ import absolute_import, division, generators, print_function, unicode_literals
import sys
from importlib import reload
sys.dont_write_bytecode = True

def addGUI(parentGUI):
    from . import ui
    reload(ui)
    
    tool = ui.EdgeLoopStitcher_activator()
    tool.ui(parentGUI)

def addScript(parentGUI):
    return False

def show(*args):
    from . import ui
    reload(ui)

    tool = ui.EdgeLoopStitcherUI()
    tool.show()