"""What a model written by compas_ifc keeps when it is read back: the tree below an element, the place of an
element without a transformation, the unit of a new model, and bodies that two files do not share.

Expected values were written before the first run (plan ``ifc_roundtrip``, Phase 1). The model: a storey lifted by
3.1 with a wall (4 x 0.3 x 1) that has no transformation; an opening below the wall; a door below the opening; a
stair with a flight below it.
"""

import ifcopenshell
import pytest
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Frame
from compas.geometry import Translation

from compas_ifc.bim import BuildingInformationModel

pytest.importorskip("compas_occ")


def box(x, y, z, at=(0, 0, 0)):
    return Brep.from_box(Box(x, y, z, frame=Frame([at[0] + x / 2, at[1] + y / 2, at[2] + z / 2])))


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    storey = bim.storeys[0]
    storey.transformation = Translation.from_vector([0, 0, 3.1])
    wall = bim.create_element("IfcWall", parent=storey, geometry=box(4, 0.3, 1), name="wall")
    opening = bim.create_element("IfcOpeningElement", parent=wall, geometry=box(1, 0.3, 0.5, at=(1, 0, 0)), name="opening")
    bim.create_element("IfcDoor", parent=opening, geometry=box(1, 0.05, 0.5, at=(1, 0, 0)), name="door")
    stair = bim.create_element("IfcStair", parent=storey, name="stair")
    bim.create_element("IfcStairFlight", parent=stair, geometry=box(1, 1, 1, at=(10, 0, 0)), name="flight")
    path = tmp_path_factory.mktemp("ifc") / "model.ifc"
    bim.save(str(path))
    return path


def test_a_child_of_an_element_is_written_as_void_fill_or_aggregate(path):
    file = ifcopenshell.open(str(path))
    assert [(r.RelatingBuildingElement.Name, r.RelatedOpeningElement.Name) for r in file.by_type("IfcRelVoidsElement")] == [("wall", "opening")]
    assert [(r.RelatingOpeningElement.Name, r.RelatedBuildingElement.Name) for r in file.by_type("IfcRelFillsElement")] == [("opening", "door")]
    assert ("stair", "flight") in [(r.RelatingObject.Name, r.RelatedObjects[0].Name) for r in file.by_type("IfcRelAggregates")]
    assert len(file.by_type("IfcRelConnectsElements", include_subtypes=False)) == 0  # a list in ifcopenshell 0.8, a tuple in 0.9


def test_the_tree_below_an_element_is_read_back(path):
    back = BuildingInformationModel(str(path), use_occ=True)
    by = {element.name: element for element in back.elements()}
    assert (by["opening"].parent.name, by["door"].parent.name, by["flight"].parent.name) == ("wall", "opening", "stair")


def test_an_element_without_a_transformation_follows_its_parent(path):
    file = ifcopenshell.open(str(path))
    assert [product.Name for product in file.by_type("IfcProduct") if not product.ObjectPlacement] == []
    back = BuildingInformationModel(str(path), use_occ=True)
    wall = next(element for element in back.elements() if element.name == "wall")
    assert wall.modeltransformation[2, 3] == pytest.approx(3.1)


def test_the_unit_of_a_new_model_is_set():
    bim = BuildingInformationModel(schema="IFC4")
    bim.unit = "m"
    assert bim.unit == "m"
    with pytest.raises(ValueError):
        bim.unit = "inch"


def test_two_files_in_one_process_do_not_share_bodies(tmp_path):
    def write(name, size):
        mesh = Box(size, size, size).to_polygonal_surface().to_mesh()
        bim = BuildingInformationModel.template(schema="IFC4", unit="m")
        for element in ("a", "b"):
            bim.create_element("IfcBuildingElementProxy", parent=bim.storeys[0], geometry=mesh, name=element)
        bim.save(str(tmp_path / name))
        return mesh, bim

    def sizes(name):
        back = BuildingInformationModel(str(tmp_path / name))
        result = {}
        for element in back.elements():
            if element.name in ("a", "b"):
                xs = [element.geometry.vertex_coordinates(vertex)[0] for vertex in element.geometry.vertices()]
                result[element.name] = pytest.approx(max(xs) - min(xs))
        return result

    mesh, _first = write("one.ifc", 1.0)  # the two elements share one body: a representation map
    write("two.ifc", 2.0)  # the same entity ids, another size
    assert sizes("one.ifc") == {"a": 1.0, "b": 1.0}
    assert sizes("two.ifc") == {"a": 2.0, "b": 2.0}  # read: not the body of the first file

    # write: the body of the first file is not reused for the same mesh object in a second file
    again = BuildingInformationModel.template(schema="IFC4", unit="m")
    for element in ("a", "b"):
        again.create_element("IfcBuildingElementProxy", parent=again.storeys[0], geometry=mesh, name=element)
    again.save(str(tmp_path / "again.ifc"))
    count = lambda name, word: (tmp_path / name).read_text().count(word + "(")  # noqa: E731
    assert [count("again.ifc", word) for word in ("IFCPOLYGONALFACESET", "IFCMAPPEDITEM")] == [count("one.ifc", word) for word in ("IFCPOLYGONALFACESET", "IFCMAPPEDITEM")]


def test_a_model_in_ifc4x3_is_made_written_and_read(tmp_path):
    bim = BuildingInformationModel.template(schema="IFC4X3", unit="m", use_occ=True)
    bim.create_element("IfcWall", parent=bim.storeys[0], geometry=box(1, 1, 1), name="wall")
    path = tmp_path / "ifc4x3.ifc"
    bim.save(str(path))
    back = BuildingInformationModel(str(path), use_occ=True)
    assert back.schema_name == "IFC4X3_ADD2"
    assert [element.name for element in back.elements() if element.name == "wall"] == ["wall"]


def test_a_voiding_feature_below_an_element_voids_it(tmp_path):
    """A child of any subtraction class is a void of its parent, not a part: expected values written before the first run.

    A beam 4 x 0.3 x 1 (1.2) with an `IfcVoidingFeature` 1 x 0.3 x 0.5 (0.15) below it: one void relation, a file
    without validation messages, the body of the beam whole (1.2) and cut by a modifier record (1.05).
    """
    import ifcopenshell.validate

    from compas_model.interactions import ModifierRecord

    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    beam = bim.create_element("IfcBeam", parent=bim.storeys[0], geometry=box(4, 0.3, 1), name="beam")
    bim.create_element("IfcVoidingFeature", parent=beam, geometry=box(1, 0.3, 0.5, at=(1, 0, 0)), name="notch")
    bim.save(str(tmp_path / "notch.ifc"))
    file = ifcopenshell.open(str(tmp_path / "notch.ifc"))
    assert [(r.RelatingBuildingElement.Name, r.RelatedOpeningElement.Name) for r in file.by_type("IfcRelVoidsElement")] == [("beam", "notch")]
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(file, log, express_rules=True)
    assert len(log.statements) == 0
    back = BuildingInformationModel(str(tmp_path / "notch.ifc"), use_occ=True, voids_as_modifiers=True)
    host = next(element for element in back.elements() if element.name == "beam")
    assert sum(1 for record in back.interaction_records() if isinstance(record, ModifierRecord)) == 1
    assert (host.base_geometry.volume, host.final_geometry.volume) == (pytest.approx(1.2, abs=1e-6), pytest.approx(1.05, abs=1e-6))


def test_the_opening_of_a_mesh_host_is_a_modifier_record(tmp_path):
    """A host whose body is a closed mesh: its opening is a modifier record, as for a BRep host. Expected values written before the first run.

    A wall 4 x 0.3 x 1 (1.2) as a mesh of 6 quads, written as a closed `IfcPolygonalFaceSet`, with an opening 1 x 0.3 x 0.5 (0.15):
    one record, the body whole (1.2) and cut (1.05). Before: no record, the body cut by ifcopenshell (1.05 and 1.05).
    """
    from compas.datastructures import Mesh
    from compas_model.interactions import ModifierRecord

    vertices = [(0, 0, 0), (4, 0, 0), (4, 0.3, 0), (0, 0.3, 0), (0, 0, 1), (4, 0, 1), (4, 0.3, 1), (0, 0.3, 1)]
    faces = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    wall = bim.create_element("IfcWall", parent=bim.storeys[0], geometry=Mesh.from_vertices_and_faces(vertices, faces), name="wall")
    bim.create_element("IfcOpeningElement", parent=wall, geometry=box(1, 0.3, 0.5, at=(1, 0, 0)), name="opening")
    bim.save(str(tmp_path / "mesh.ifc"))
    back = BuildingInformationModel(str(tmp_path / "mesh.ifc"), use_occ=True, voids_as_modifiers=True)
    host = next(element for element in back.elements() if element.name == "wall")
    assert sum(1 for record in back.interaction_records() if isinstance(record, ModifierRecord)) == 1
    assert (host.base_geometry.volume, host.final_geometry.volume) == (pytest.approx(1.2, abs=1e-6), pytest.approx(1.05, abs=1e-6))


def test_the_material_of_an_element_is_written_and_read_back(tmp_path):
    """A material of the model is written as one `IfcMaterial` with its name, shared by its elements. Expected values written before the first run.

    Two walls with one `Material("concrete")` and one wall without: one `IfcMaterial`, one `IfcRelAssociatesMaterial` of two
    objects, no validation messages; read back, the names "concrete", "concrete", None, and one material in the model.
    """
    import ifcopenshell.validate
    from compas_model.materials import Material

    bim = BuildingInformationModel.template(schema="IFC4", unit="m", use_occ=True)
    concrete = Material(name="concrete")
    bim.add_material(concrete)
    for i, material in enumerate((concrete, concrete, None)):
        bim.create_element("IfcWall", parent=bim.storeys[0], geometry=box(1, 0.2, 1, at=(2 * i, 0, 0)), name=f"w{i}", material=material)
    bim.save(str(tmp_path / "material.ifc"))
    file = ifcopenshell.open(str(tmp_path / "material.ifc"))
    assert [m.Name for m in file.by_type("IfcMaterial")] == ["concrete"]
    assert [len(r.RelatedObjects) for r in file.by_type("IfcRelAssociatesMaterial")] == [2]
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(file, log, express_rules=True)
    assert len(log.statements) == 0
    back = BuildingInformationModel(str(tmp_path / "material.ifc"), use_occ=True)
    walls = sorted((e for e in back.elements() if e.ifc_type == "IfcWall"), key=lambda e: e.name)
    assert [w.material.name if w.material else None for w in walls] == ["concrete", "concrete", None]
    assert len(list(back.materials())) == 1


@pytest.mark.parametrize("users", [2, 3])
def test_a_geometry_object_of_several_elements_gives_a_valid_file(tmp_path, users):
    # one geometry object given to several elements is written once, as a representation map; every element that
    # uses it has a mapped item, the first one too: a shape representation has one user (IfcShapeModel.WR11)
    import ifcopenshell.validate

    from compas_ifc.element import GenericElement

    bim = BuildingInformationModel(schema="IFC4", use_occ=True, name="shared")
    brep = Brep.from_box(Box(1, 1, 1))
    for index in range(users):
        bim.add_element(GenericElement(ifc_type="IfcBuildingElementProxy", geometry=brep, transformation=Translation.from_vector([2 * index, 0, 0]), name=f"e{index}"))
    bim.save(str(tmp_path / "shared.ifc"))

    file = ifcopenshell.open(str(tmp_path / "shared.ifc"))
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(file, log, express_rules=True)
    assert [statement["attribute"] for statement in log.statements] == []
    assert (len(file.by_type("IfcRepresentationMap")), len(file.by_type("IfcMappedItem"))) == (1, users)
    inner = file.by_type("IfcRepresentationMap")[0].MappedRepresentation
    assert [entity.is_a() for entity in file.get_inverse(inner)] == ["IfcRepresentationMap"]

    back = BuildingInformationModel(str(tmp_path / "shared.ifc"), use_occ=True)
    bodies = [element for element in back.elements() if element.name and element.name.startswith("e")]
    assert sorted(element.name for element in bodies) == [f"e{index}" for index in range(users)]
    assert [element.geometry.volume for element in bodies] == pytest.approx([1.0] * users)
