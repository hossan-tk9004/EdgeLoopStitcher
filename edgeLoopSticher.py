# -*- coding: utf-8 -*-
from __future__ import absolute_import, division, generators, print_function, unicode_literals
import sys

sys.dont_write_bytecode = True
"""
Target edge based loop split / align tool.

処理内容:
- source edge loop と target edge loop を受け取る
- target edge を 1 本ずつ処理する
    - target edge の始点 / 終点を、source loop 上の最近傍頂点へ合わせる
    - 対応した source 始点 / 終点の間にある source 頂点を列挙
    - その source 頂点位置に合わせて、処理中の target edge を分割
    - 分割でできた target 頂点を source 頂点位置へ移動
- progressWindow で進捗表示
- undo chunk で 1 回の undo にまとめる

Maya Python API 2.0 使用。
"""

import re
import math
import maya.cmds as cmds
import maya.api.OpenMaya as om


_EDGE_RE = re.compile(r"(.+)\.e\[(\d+)\]")


# ------------------------------------------------------------
# Progress
# ------------------------------------------------------------

class ProgressReporter(object):
    def __init__(self, title, max_value=100, use_progress=True, use_display=True):
        self.title = title
        self.max_value = max(1, int(max_value))
        self.use_progress = use_progress
        self.use_display = use_display
        self.current = 0

        if self.use_progress:
            cmds.progressWindow(
                title=self.title,
                progress=0,
                maxValue=self.max_value,
                status="Start...",
                isInterruptable=True
            )

    def info(self, message):
        if self.use_display:
            om.MGlobal.displayInfo(message)

    def step(self, message=None, value=None):
        if value is None:
            self.current += 1
        else:
            self.current = int(value)

        self.current = max(0, min(self.current, self.max_value))

        if message:
            self.info(message)

        if self.use_progress:
            if cmds.progressWindow(q=True, isCancelled=True):
                raise RuntimeError("Process cancelled by user.")

            cmds.progressWindow(
                e=True,
                progress=self.current,
                status=message or ""
            )

    def close(self):
        if self.use_progress:
            try:
                cmds.progressWindow(endProgress=True)
            except Exception:
                pass


# ------------------------------------------------------------
# Component utilities
# ------------------------------------------------------------

def _flatten(components):
    return cmds.ls(components or [], fl=True) or []


def _parse_edge(edge):
    m = _EDGE_RE.match(edge)
    if not m:
        raise ValueError("Invalid edge component: {}".format(edge))
    return m.group(1), int(m.group(2))


def _edge_components_to_indices(edges):
    edges = _flatten(edges)

    if not edges:
        raise ValueError("No edge components given.")

    mesh_name = None
    indices = []

    for edge in edges:
        mesh, index = _parse_edge(edge)

        if mesh_name is None:
            mesh_name = mesh
        elif mesh != mesh_name:
            raise ValueError("All edges must belong to the same mesh.")

        indices.append(index)

    return mesh_name, indices


# ------------------------------------------------------------
# OpenMaya mesh wrapper
# ------------------------------------------------------------

class MeshApi(object):
    def __init__(self, mesh_name):
        self.mesh_name = mesh_name
        self.dag_path = self._get_dag_path(mesh_name)
        self.fn = om.MFnMesh(self.dag_path)
        self.refresh()

    @staticmethod
    def _get_dag_path(mesh_name):
        sel = om.MSelectionList()
        sel.add(mesh_name)
        return sel.getDagPath(0)

    def refresh(self):
        self.points = self.fn.getPoints(om.MSpace.kWorld)
        self.num_vertices = self.fn.numVertices
        self.num_edges = self.fn.numEdges
        self.edge_pair_to_index = {}

        for edge_index in range(self.num_edges):
            v0, v1 = self.fn.getEdgeVertices(edge_index)
            self.edge_pair_to_index[tuple(sorted((v0, v1)))] = edge_index

    def get_edge_vertices(self, edge_index):
        return self.fn.getEdgeVertices(int(edge_index))

    def point(self, vertex_index):
        return self.points[int(vertex_index)]

    def set_point(self, vertex_index, point):
        if not isinstance(point, om.MPoint):
            point = om.MPoint(point[0], point[1], point[2])

        self.fn.setPoint(int(vertex_index), point, om.MSpace.kWorld)
        self.points[int(vertex_index)] = point

    def find_edge_between_vertices(self, v0, v1):
        key = tuple(sorted((int(v0), int(v1))))
        return self.edge_pair_to_index.get(key)

    def update_surface(self):
        self.fn.updateSurface()


# ------------------------------------------------------------
# Math
# ------------------------------------------------------------

def _dist2(a, b):
    dx = a.x - b.x
    dy = a.y - b.y
    dz = a.z - b.z
    return dx * dx + dy * dy + dz * dz


def _dist(a, b):
    return math.sqrt(_dist2(a, b))


def _project_param_point_to_segment(point, a, b):
    ab = b - a
    ap = point - a

    denom = ab * ab
    if denom <= 1.0e-12:
        return 0.0

    t = (ap * ab) / denom
    return max(0.0, min(1.0, t))


def _nearest_vertex_from_points(point, candidate_indices, point_dict):
    best_index = None
    best_d2 = None

    for index in candidate_indices:
        d2 = _dist2(point, point_dict[index])
        if best_index is None or d2 < best_d2:
            best_index = index
            best_d2 = d2

    return best_index, math.sqrt(best_d2) if best_d2 is not None else None


# ------------------------------------------------------------
# Source loop ordering
# ------------------------------------------------------------

def _build_edge_graph(mesh_api, edge_indices):
    adjacency = {}

    for edge_index in edge_indices:
        v0, v1 = mesh_api.get_edge_vertices(edge_index)

        adjacency.setdefault(v0, []).append(v1)
        adjacency.setdefault(v1, []).append(v0)

    return adjacency


def order_edge_loop_vertices(mesh_api, edge_indices):
    """
    source edge loop を順序付き頂点配列にする。
    開いたエッジ列にも対応。
    """
    adjacency = _build_edge_graph(mesh_api, edge_indices)

    endpoints = [v for v, connected in adjacency.items() if len(connected) == 1]
    is_closed = len(endpoints) == 0

    if is_closed:
        start = sorted(adjacency.keys())[0]
    else:
        if len(endpoints) != 2:
            raise RuntimeError(
                "Selected source edges are not a clean loop or chain. "
                "Endpoint count: {}".format(len(endpoints))
            )
        start = endpoints[0]

    ordered = [start]
    prev = None
    current = start

    while True:
        candidates = [v for v in adjacency[current] if v != prev]

        if not candidates:
            break

        next_v = candidates[0]

        if is_closed and next_v == start:
            break

        if next_v in ordered:
            break

        ordered.append(next_v)
        prev = current
        current = next_v

        if len(ordered) > len(adjacency):
            raise RuntimeError("Source loop ordering failed.")

    return ordered, is_closed


def get_source_vertices_between(
    ordered_source_vertices,
    start_source_vertex,
    end_source_vertex,
    is_closed,
    path_strategy="shortest"
):
    """
    source loop 上で start_source_vertex から end_source_vertex までの頂点列を返す。

    戻り値は start/end を含む。

    path_strategy:
        "shortest" : 閉じたループの場合、頂点数が少ない側を使う
        "forward"  : ordered_source_vertices の順方向を使う
        "backward" : ordered_source_vertices の逆方向を使う
    """
    vertices = list(ordered_source_vertices)

    if start_source_vertex not in vertices:
        raise ValueError("start_source_vertex is not in source loop.")

    if end_source_vertex not in vertices:
        raise ValueError("end_source_vertex is not in source loop.")

    start_i = vertices.index(start_source_vertex)
    end_i = vertices.index(end_source_vertex)

    if start_i == end_i:
        return [start_source_vertex]

    if not is_closed:
        if start_i < end_i:
            return vertices[start_i:end_i + 1]
        else:
            return list(reversed(vertices[end_i:start_i + 1]))

    # closed loop
    n = len(vertices)

    forward = []
    i = start_i
    while True:
        forward.append(vertices[i])
        if i == end_i:
            break
        i = (i + 1) % n

    backward = []
    i = start_i
    while True:
        backward.append(vertices[i])
        if i == end_i:
            break
        i = (i - 1) % n

    if path_strategy == "forward":
        return forward

    if path_strategy == "backward":
        return backward

    # default shortest
    if len(forward) <= len(backward):
        return forward

    return backward


# ------------------------------------------------------------
# Main processing per target edge
# ------------------------------------------------------------

def split_current_target_edge_by_source_vertices(
    source_points_snapshot,
    source_path_vertices,
    target_api,
    target_start_vertex,
    target_end_vertex,
    endpoint_tolerance=1.0e-5,
    construction_history=False,
    progress=None
):
    """
    1本の target edge を、source_path_vertices の中間頂点位置で分割する。

    source_path_vertices は start/end を含む。
    中間頂点だけを使って target edge を分割する。
    """
    if len(source_path_vertices) <= 2:
        return []

    split_results = []

    interior_source_vertices = source_path_vertices[1:-1]

    current_start_vertex = int(target_start_vertex)
    current_end_vertex = int(target_end_vertex)

    for source_vertex in interior_source_vertices:
        source_point = source_points_snapshot[source_vertex]

        target_api.refresh()

        current_edge_index = target_api.find_edge_between_vertices(
            current_start_vertex,
            current_end_vertex
        )

        if current_edge_index is None:
            cmds.warning(
                "Could not find current target edge between vtx {} and vtx {}. "
                "Skip remaining splits on this edge.".format(
                    current_start_vertex,
                    current_end_vertex
                )
            )
            break

        p0 = target_api.point(current_start_vertex)
        p1 = target_api.point(current_end_vertex)

        t = _project_param_point_to_segment(source_point, p0, p1)

        if t <= endpoint_tolerance or t >= 1.0 - endpoint_tolerance:
            cmds.warning(
                "Split parameter is too close to edge endpoint. "
                "source vtx: {}, edge: {}, t: {}".format(
                    source_vertex,
                    current_edge_index,
                    t
                )
            )
            continue

        before_vertex_count = target_api.num_vertices

        cmds.polySplit(
            target_api.mesh_name,
            ip=[(int(current_edge_index), float(t))],
            ch=construction_history
        )

        target_api.refresh()

        after_vertex_count = target_api.num_vertices

        new_vertex_candidates = list(range(before_vertex_count, after_vertex_count))

        if new_vertex_candidates:
            new_vertex, _ = _nearest_vertex_from_points(
                source_point,
                new_vertex_candidates,
                {i: target_api.point(i) for i in new_vertex_candidates}
            )
        else:
            # 念のための fallback
            all_indices = list(range(target_api.num_vertices))
            new_vertex, _ = _nearest_vertex_from_points(
                source_point,
                all_indices,
                {i: target_api.point(i) for i in all_indices}
            )

        if new_vertex is None:
            cmds.warning(
                "Could not detect new split vertex for source vertex {}.".format(
                    source_vertex
                )
            )
            continue

        target_api.set_point(new_vertex, source_point)
        target_api.update_surface()

        split_results.append({
            "source_vertex": int(source_vertex),
            "target_new_vertex": int(new_vertex),
            "edge_index": int(current_edge_index),
            "param": float(t),
        })

        if progress:
            progress.info(
                "    Split source vtx {} -> target new vtx {}, param {:.4f}".format(
                    source_vertex,
                    new_vertex,
                    t
                )
            )

        # 次の分割は「新しくできた頂点」から「元の終点」までのエッジに対して行う
        current_start_vertex = int(new_vertex)

    return split_results


def process_target_edges_by_source_loop(
    source_edges,
    target_edges,
    path_strategy="shortest",
    construction_history=False,
    use_progress=True,
    use_display=True
):
    """
    指定フロー版のメイン関数。

    Parameters
    ----------
    source_edges : list[str]
        source edge loop components.

    target_edges : list[str]
        target edge components.
        この target edge を for 文で 1 本ずつ処理する。

    path_strategy : str
        closed source loop で start/end 間の経路が2通りある場合の選び方。
        "shortest", "forward", "backward"

    construction_history : bool
        polySplit の construction history。

    use_progress : bool
        progressWindow を表示するか。

    use_display : bool
        om.MGlobal.displayInfo でログを出すか。

    Returns
    -------
    dict
    """
    source_mesh, source_edge_indices = _edge_components_to_indices(source_edges)
    target_mesh, target_edge_indices = _edge_components_to_indices(target_edges)

    source_api = MeshApi(source_mesh)
    target_api = MeshApi(target_mesh)

    ordered_source_vertices, source_is_closed = order_edge_loop_vertices(
        source_api,
        source_edge_indices
    )

    # 処理中に target 頂点を動かすため、source 側の座標は最初に固定しておく
    source_points_snapshot = {
        v: om.MPoint(source_api.point(v))
        for v in ordered_source_vertices
    }

    progress = ProgressReporter(
        title="Process Target Edges",
        max_value=len(target_edge_indices),
        use_progress=use_progress,
        use_display=use_display
    )

    result = {
        "source_mesh": source_mesh,
        "target_mesh": target_mesh,
        "source_vertices_ordered": list(ordered_source_vertices),
        "source_is_closed": source_is_closed,
        "processed_edges": [],
        "split_results": [],
    }

    cmds.undoInfo(openChunk=True, chunkName="Process Target Edges By Source Loop")

    try:
        progress.info("Start target edge processing.")
        progress.info("Source mesh: {}".format(source_mesh))
        progress.info("Target mesh: {}".format(target_mesh))
        progress.info("Source vertices: {}".format(len(ordered_source_vertices)))
        progress.info("Target edges: {}".format(len(target_edge_indices)))

        for i, original_target_edge_index in enumerate(target_edge_indices):
            target_api.refresh()

            progress.step(
                "Processing target edge {}/{}.".format(
                    i + 1,
                    len(target_edge_indices)
                ),
                i + 1
            )

            # 重要:
            # polySplit 後は edge index が変わる可能性があるため、
            # 元の target edge index から一度 endpoint vertex を取得し、
            # その endpoint pair で現在の edge を再検索する。
            try:
                tv0, tv1 = target_api.get_edge_vertices(original_target_edge_index)
            except Exception:
                cmds.warning(
                    "Could not read original target edge index {}. Skipped.".format(
                        original_target_edge_index
                    )
                )
                continue

            current_edge_index = target_api.find_edge_between_vertices(tv0, tv1)

            if current_edge_index is None:
                cmds.warning(
                    "Target edge between vtx {} and vtx {} was not found. Skipped.".format(
                        tv0,
                        tv1
                    )
                )
                continue

            # target edge の始点 / 終点に最も近い source vertex を探す
            target_start_point = target_api.point(tv0)
            target_end_point = target_api.point(tv1)

            source_start_vertex, start_distance = _nearest_vertex_from_points(
                target_start_point,
                ordered_source_vertices,
                source_points_snapshot
            )

            source_end_vertex, end_distance = _nearest_vertex_from_points(
                target_end_point,
                ordered_source_vertices,
                source_points_snapshot
            )

            if source_start_vertex is None or source_end_vertex is None:
                cmds.warning(
                    "Could not find nearest source vertices for target edge {}.".format(
                        current_edge_index
                    )
                )
                continue

            if source_start_vertex == source_end_vertex:
                cmds.warning(
                    "Target edge {} endpoints matched to the same source vertex {}. Skipped.".format(
                        current_edge_index,
                        source_start_vertex
                    )
                )
                continue

            progress.info(
                "  Target edge {}: target vtx {} -> source vtx {}, target vtx {} -> source vtx {}".format(
                    current_edge_index,
                    tv0,
                    source_start_vertex,
                    tv1,
                    source_end_vertex
                )
            )

            # target edge の始点 / 終点を source 頂点位置へ合わせる
            target_api.set_point(tv0, source_points_snapshot[source_start_vertex])
            target_api.set_point(tv1, source_points_snapshot[source_end_vertex])
            target_api.update_surface()

            # source loop 上で、合わせた始点 / 終点間の source 頂点を列挙
            source_path_vertices = get_source_vertices_between(
                ordered_source_vertices=ordered_source_vertices,
                start_source_vertex=source_start_vertex,
                end_source_vertex=source_end_vertex,
                is_closed=source_is_closed,
                path_strategy=path_strategy
            )

            unmatched_source_vertices = source_path_vertices[1:-1]

            progress.info(
                "  Source path vertices: {}, interior vertices to split: {}".format(
                    len(source_path_vertices),
                    len(unmatched_source_vertices)
                )
            )

            # その中間 source 頂点の位置で、処理中 target edge に分割を追加
            split_results = split_current_target_edge_by_source_vertices(
                source_points_snapshot=source_points_snapshot,
                source_path_vertices=source_path_vertices,
                target_api=target_api,
                target_start_vertex=tv0,
                target_end_vertex=tv1,
                construction_history=construction_history,
                progress=progress
            )

            result["processed_edges"].append({
                "target_edge_index_original": int(original_target_edge_index),
                "target_edge_index_current": int(current_edge_index),
                "target_start_vertex": int(tv0),
                "target_end_vertex": int(tv1),
                "source_start_vertex": int(source_start_vertex),
                "source_end_vertex": int(source_end_vertex),
                "source_path_vertices": list(source_path_vertices),
                "unmatched_source_vertices": list(unmatched_source_vertices),
                "start_distance": float(start_distance),
                "end_distance": float(end_distance),
                "split_count": len(split_results),
            })

            result["split_results"].extend(split_results)

        progress.info("Finished target edge processing.")
        progress.info("Total split count: {}".format(len(result["split_results"])))

        return result

    except Exception as e:
        om.MGlobal.displayError(
            "Process failed. You can undo this operation with one Undo. Error: {}".format(e)
        )
        raise

    finally:
        progress.close()
        cmds.undoInfo(closeChunk=True)
'''
import maya.cmds as cmds

# 1. ソースエッジループを選択して実行
edges1 = cmds.ls(sl=True, fl=True)

# 2. ターゲットエッジループを選択して実行
edges2 = cmds.ls(sl=True, fl=True)

if len(edges1)>len(edges2):
    source_edges = edges1
    target_edges = edges2
else :
    source_edges = edges2
    target_edges = edges1


# 3. 実行
result = process_target_edges_by_source_loop(
    source_edges=source_edges,
    target_edges=target_edges,
    path_strategy="shortest",
    construction_history=False,
    use_progress=True,
    use_display=True
)

print("Processed edges:", len(result["processed_edges"]))
print("Split count:", len(result["split_results"]))
'''