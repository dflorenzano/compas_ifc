"""A BRep written by compas_ifc as an IfcAdvancedBrep and read back: closed edge loops, a body without a solid,
a solid when it is read (also an IfcFacetedBrep of another tool), and the opening of a BRep host as a modifier record.

Expected values were written before the first run (plan ``ifc_roundtrip``, Phase 2).
"""

import ifcopenshell
import ifcopenshell.guid
import pytest
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Frame
from compas.tolerance import TOL

from compas_ifc.bim import BuildingInformationModel

pytest.importorskip("compas_occ")

from compas_model.interactions import ModifierRecord  # noqa: E402
from OCC.Core.BRep import BRep_Builder  # noqa: E402
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: E402
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_MakePolygon  # noqa: E402
from OCC.Core.gp import gp_Pnt  # noqa: E402
from OCC.Core.TopoDS import TopoDS_Compound  # noqa: E402
from OCC.Core.TopoDS import TopoDS_Shell  # noqa: E402
from OCC.Core.TopoDS import TopoDS_Solid  # noqa: E402


def box(x, y, z, at=(0, 0, 0)):
    return Brep.from_box(Box(x, y, z, frame=Frame([at[0] + x / 2, at[1] + y / 2, at[2] + z / 2])))


def faces_of_unit_box(dx=0.0):
    """Six faces of a unit box, outward, each with its own edges (as a faceted body read from a file)."""
    points = [(dx + x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    faces = []
    for quad in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
        polygon = BRepBuilderAPI_MakePolygon()
        for i in quad:
            polygon.Add(gp_Pnt(*points[i]))
        polygon.Close()
        faces.append(BRepBuilderAPI_MakeFace(polygon.Wire()).Face())
    return faces


def solid_without_shared_edges():
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in faces_of_unit_box():
        builder.Add(shell, face)
    solid = TopoDS_Solid()
    builder.MakeSolid(solid)
    builder.Add(solid, shell)
    return Brep.from_native(solid)


def two_open_boxes():
    """Five faces of each of two boxes: no solid, also after sew and make_solid."""
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for face in faces_of_unit_box()[:5] + faces_of_unit_box(3.0)[:5]:
        builder.Add(compound, face)
    return Brep.from_native(compound)


def write(tmp_path, bodies):
    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    for name, body in bodies.items():
        bim.create_element("IfcBuildingElementProxy", parent=bim.storeys[0], geometry=body, name=name)
    path = tmp_path / "bodies.ifc"
    bim.save(str(path))
    return path


def loops_not_closed(path):
    """The edge loops that break IfcEdgeLoop.IsContinuous or IsClosed: the end of an edge is not the start of the next."""

    def ends(oriented_edge):
        edge = oriented_edge.EdgeElement
        start, end = (TOL.geometric_key(v.VertexGeometry.Coordinates) for v in (edge.EdgeStart, edge.EdgeEnd))
        return (start, end) if oriented_edge.Orientation else (end, start)

    broken = 0
    for loop in ifcopenshell.open(str(path)).by_type("IfcEdgeLoop"):
        edges = [ends(oriented_edge) for oriented_edge in loop.EdgeList]
        broken += any(edges[i][1] != edges[(i + 1) % len(edges)][0] for i in range(len(edges)))
    return broken


def test_a_solid_whose_faces_do_not_share_their_edges_is_written_with_closed_loops(tmp_path):
    body = solid_without_shared_edges()
    assert (len(body.solids), len(body.edges)) == (1, 24)
    path = write(tmp_path, {"body": body})
    assert len(ifcopenshell.open(str(path)).by_type("IfcEdgeLoop")) == 6
    assert loops_not_closed(path) == 0


def test_a_body_without_a_solid_is_written(tmp_path):
    path = write(tmp_path, {"open": two_open_boxes()})
    assert len(ifcopenshell.open(str(path)).by_type("IfcAdvancedBrep")) == 2  # one per shell
    assert loops_not_closed(path) == 0


def test_an_advanced_brep_is_read_back_as_a_solid(tmp_path):
    path = write(tmp_path, {"box": box(1, 1, 1), "faceted": solid_without_shared_edges()})
    back = {element.name: element.geometry for element in BuildingInformationModel(str(path), use_occ=True).elements() if element.name in ("box", "faceted")}
    assert {name: len(body.solids) for name, body in back.items()} == {"box": 1, "faceted": 1}
    assert {name: body.volume for name, body in back.items()} == {"box": pytest.approx(1.0), "faceted": pytest.approx(1.0)}


def test_a_faceted_brep_is_read_as_a_solid(tmp_path):
    path = write(tmp_path, {"box": box(1, 1, 1)})
    file = ifcopenshell.open(str(path))
    product = next(p for p in file.by_type("IfcBuildingElementProxy") if p.Name == "box")
    points = [file.createIfcCartesianPoint((float(x), float(y), float(z))) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))  # outward
    faces = [file.createIfcFace([file.createIfcFaceOuterBound(file.createIfcPolyLoop([points[i] for i in quad]), True)]) for quad in quads]
    representation = product.Representation.Representations[0]
    shape = file.createIfcShapeRepresentation(representation.ContextOfItems, "Body", "Brep", [file.createIfcFacetedBrep(file.createIfcClosedShell(faces))])
    definition = file.createIfcProductDefinitionShape(None, None, [shape])
    faceted = file.createIfcBuildingElementProxy(ifcopenshell.guid.new(), product.OwnerHistory, "faceted", None, None, product.ObjectPlacement, definition)
    container = next(r for r in file.by_type("IfcRelContainedInSpatialStructure") if product in r.RelatedElements)
    container.RelatedElements = list(container.RelatedElements) + [faceted]
    file.write(str(path))
    body = next(element.geometry for element in BuildingInformationModel(str(path), use_occ=True).elements() if element.name == "faceted")
    assert (len(body.solids), body.volume) == (1, pytest.approx(1.0))


def test_the_opening_of_a_brep_host_is_a_modifier_record_after_a_round_trip(tmp_path):
    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    wall = bim.create_element("IfcWall", parent=bim.storeys[0], geometry=box(4, 0.3, 1), name="wall")
    bim.create_element("IfcOpeningElement", parent=wall, geometry=box(1, 0.3, 0.5, at=(1, 0, 0)), name="opening")
    path = tmp_path / "wall.ifc"
    bim.save(str(path))
    back = BuildingInformationModel(str(path), use_occ=True, voids_as_modifiers=True)
    assert sum(isinstance(record, ModifierRecord) for record in back.interaction_records()) == 1
    host = next(element for element in back.elements() if element.name == "wall")
    assert host.base_geometry.volume == pytest.approx(1.2)  # the body without its opening
