# -*- coding: utf-8 -*-
from __future__ import absolute_import, division, generators, print_function, unicode_literals
import sys
from importlib import reload

from modelingUtilityTools.toolModules.BBBOXSelector.BBBoxSelector import BBBoxSelector
sys.dont_write_bytecode = True

import maya.cmds as cmds
from maya.common.ui import LayoutManager

from . import edgeLoopSticher
reload(edgeLoopSticher)

def DoStitch(
            edge1, edge2,
            showProgress=False, printDebugInfo=False,
            *args
        ):
    selection = cmds.ls(sl=True)
    edge1 = edge1.split(',') if edge1 else []
    edge2 = edge2.split(',') if edge2 else []
    try:
        cmds.select(edge1, r=True)
        cmds.select(edge2, r=True)
    except Exception as e:
        cmds.warning(f'Failed to select edges. Please check the edge names.\nError: {e}')
        return

    if len(edge1)>len(edge2):
        source_edges = edge1
        target_edges = edge2
    else :
        source_edges = edge2
        target_edges = edge1

    result = edgeLoopSticher.process_target_edges_by_source_loop(
                                source_edges=source_edges,
                                target_edges=target_edges,
                                path_strategy="shortest",
                                construction_history=False,
                                use_progress=showProgress,
                                use_display=printDebugInfo
                            )

    print("Processed edges:", len(result["processed_edges"]))
    print("Split count:", len(result["split_results"]))

class EdgeLoopStitcherUI():
    def __init__(self):
        self.windowName = 'EdgeLoopStitcherUI'
        self.edge1 = ''
        self.edge2 = ''

        self.showProgress = True
        self.printDebugInfo = False
        pass

    def stitch(self, *args):
        DoStitch(
            self.edge1, self.edge2,
            showProgress=self.showProgress,
            printDebugInfo=self.printDebugInfo
        )
    
    def setEdge(self, edgeAttr, *args):
        selection = cmds.ls(sl=True, fl=True)
        if not selection:
            cmds.warning('Please select an edge.')
            return
        
        edgeName = ','.join(selection)
        
        setattr(self, edgeAttr, edgeName)
        cmds.textField(
            getattr(self, f'{edgeAttr}Fld'), e=True, text=edgeName
        )

    def show(self, *args, **kwargs):
        if cmds.window(self.windowName, exists=True):
            cmds.deleteUI(self.windowName)

        self.window = cmds.window(
                self.windowName, title='Edge Loop Stitcher', 
            )
        
        self.ui()

        cmds.showWindow(self.window)

    def ui(self, *args):
        with LayoutManager(cmds.columnLayout(adj=True, co=('both', 2))):
            with LayoutManager(cmds.rowColumnLayout(nc=3, adj=2)):
                cmds.text(l='Edge1 : ')
                self.edge1Fld = cmds.textField(
                    tx=self.edge1
                )
                cmds.button(
                    l='Set edge', w=8,
                    c=lambda *args: self.setEdge('edge1')
                )

                cmds.text(l='Edge2 : ')
                self.edge2Fld = cmds.textField(
                    tx=self.edge2
                )
                cmds.button(
                    l='Set edge', w=80,
                    c=lambda *args: self.setEdge('edge2')
                )
            cmds.checkBox(
                l='Show Progress',
                v=self.showProgress,
                onc=lambda *args: setattr(self, 'showProgress', True),
                ofc=lambda *args: setattr(self, 'showProgress', False),
            )
            cmds.checkBox(
                l='Print Debug Info',
                v=self.printDebugInfo,
                onc=lambda *args: setattr(self, 'printDebugInfo', True),
                ofc=lambda *args: setattr(self, 'printDebugInfo', False),
            )
            cmds.separator()
            cmds.button(l='Stitch', c=self.stitch)
            cmds.separator()

class EdgeLoopStitcher_activator():

    def __init__(self):
        self.windowName = "EdgeLoopStitcher_activator"
        pass
    
    def showTool(self, *args, **kwargs):
        tool = EdgeLoopStitcherUI()
        tool.show()

    def ui(self, parent):
        col = cmds.columnLayout(adj=True, parent=parent)
        cmds.button(
            l="Show Edge Loop Stitcher Tool",
            c=self.showTool
            )
        cmds.setParent('..')

        return col

    def show(self):
        if cmds.window(self.windowName, exists=True):
            cmds.deleteUI(self.windowName)
        cmds.window(self.windowName)
        self.ui(self.windowName)

        cmds.showWindow(self.windowName)