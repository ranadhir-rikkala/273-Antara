import pytest

from api.scim import services
from api.scim.services import ENTERPRISE, ScimError
from common.models import DirectoryAccount, DirectoryEntry, ScimGroup
from tests.fakes import FakeAudit, FakeLifecycleStarter, FakeScimDirectory, FakeScimGroups

BASE = "https://antara.test/scim/v2"
TEMPLATE = "persona-{user_id}@p.iam.gserviceaccount.com"
ROLES = [ScimGroup(role, role, "", role) for role in ("employees", "contractors", "managers")]


def account(user_id: str, department: str = "Engineering", manager: str | None = "carol", **extra) -> DirectoryAccount:
    entry = DirectoryEntry(user_id, user_id.title(), "Engineer", department, manager, ["employees"], "local", True, "")
    return DirectoryAccount(entry, **extra)


def world(*accounts: DirectoryAccount, groups=ROLES):
    store = FakeScimDirectory([account("carol", manager=None), account("fiona", "Finance", None), *accounts])
    scim_groups = FakeScimGroups(groups)
    scim_groups.directory = store
    return store, scim_groups, FakeLifecycleStarter(), FakeAudit()


NINA = {
    "schemas": [services.USER, ENTERPRISE],
    "userName": "Nina.Shah@northwind.example",
    "externalId": "entra-nina",
    "name": {"givenName": "Nina", "familyName": "Shah"},
    "title": "Finance analyst",
    "active": True,
    "emails": [{"value": "other@x", "primary": False}, {"value": "nina@northwind.example", "primary": True}],
    ENTERPRISE: {"department": "Finance", "manager": {"value": "fiona"}},
}


async def create(store, groups, lifecycle, audit, body=NINA):
    return await services.create_user(body, store, groups, lifecycle, audit, TEMPLATE, BASE)


async def test_a_provisioned_user_joins_the_directory_and_starts_a_joiner() -> None:
    store, groups, lifecycle, audit = world()
    user = await create(store, groups, lifecycle, audit)
    assert (user["id"], user["userName"], user["displayName"], user["active"]) == (
        "nina.shah",
        "Nina.Shah@northwind.example",
        "Nina Shah",
        True,
    )
    assert user[ENTERPRISE] == {"department": "Finance", "manager": {"value": "fiona"}}
    assert user["emails"] == [{"value": "nina@northwind.example", "type": "work", "primary": True}]
    assert user["groups"] == [{"value": "employees", "display": "employees"}]
    assert user["externalId"] == "entra-nina" and user["meta"]["location"] == f"{BASE}/Users/nina.shah"
    entry = store.accounts["nina.shah"].entry
    assert (entry.source, entry.cloud_principal, entry.groups) == (
        "scim",
        "persona-nina.shah@p.iam.gserviceaccount.com",
        ["employees"],
    )
    assert lifecycle.started == [("joiner", "nina.shah", "scim")]
    assert audit.entries[0][:2] == ("scim", "scim.user-created")


async def test_a_second_user_with_the_same_name_is_refused_and_a_clashing_id_gets_a_suffix() -> None:
    store, groups, lifecycle, audit = world()
    await create(store, groups, lifecycle, audit)
    with pytest.raises(ScimError) as clash:
        await create(store, groups, lifecycle, audit, {**NINA, "externalId": ""})
    assert (clash.value.status, clash.value.scim_type) == (409, "uniqueness")
    other = await create(store, groups, lifecycle, audit, {"userName": "nina.shah@other.example", "displayName": "N2"})
    assert other["id"] == "nina.shah2"
    short = await create(store, groups, lifecycle, audit, {"userName": "7@x", "userType": "Guest", "active": "False"})
    assert short["id"] == "u-7" and store.accounts["u-7"].entry.groups == ["contractors"]
    assert lifecycle.started[-1] == ("joiner", "nina.shah2", "scim")
    with pytest.raises(ScimError, match="userName is required"):
        await create(store, groups, lifecycle, audit, {"displayName": "Nobody"})


async def test_a_seeded_person_is_matched_by_user_name_so_the_idp_links_instead_of_duplicating() -> None:
    store, groups, lifecycle, audit = world()
    found = await services.list_users('userName eq "carol@northwind.example"', None, None, store, groups, BASE)
    assert [user["id"] for user in found["Resources"]] == ["carol"] and found["totalResults"] == 1
    linked = await services.update_user(
        "carol",
        {"Operations": [{"op": "Replace", "path": "userName", "value": "carol@northwind.example"}]},
        store,
        groups,
        lifecycle,
        audit,
        TEMPLATE,
        BASE,
    )
    assert linked["userName"] == "carol@northwind.example" and lifecycle.started == []


async def test_users_are_listed_in_pages_and_filtered_by_id_and_external_id() -> None:
    store, groups, lifecycle, audit = world()
    await create(store, groups, lifecycle, audit)
    page = await services.list_users(None, 2, 1, store, groups, BASE)
    assert (page["totalResults"], page["startIndex"], page["itemsPerPage"]) == (3, 2, 1)
    assert page["Resources"][0]["id"] == "fiona"
    by_id = await services.list_users('id eq "fiona"', None, None, store, groups, BASE)
    assert by_id["Resources"][0]["id"] == "fiona"
    external = await services.list_users('externalId eq "entra-nina"', None, None, store, groups, BASE)
    assert external["Resources"][0]["id"] == "nina.shah"
    none = await services.list_users('userName eq "ghost@x"', 0, 500, store, groups, BASE)
    assert (none["totalResults"], none["Resources"], none["startIndex"]) == (0, [], 1)
    with pytest.raises(ScimError) as bad:
        await services.list_users('title co "x"', None, None, store, groups, BASE)
    assert (bad.value.status, bad.value.scim_type) == (400, "invalidFilter")
    with pytest.raises(ScimError) as missing:
        await services.get_user("ghost", store, groups, BASE)
    assert missing.value.status == 404


async def test_entra_style_patches_move_the_person_and_start_a_mover() -> None:
    store, groups, lifecycle, audit = world(account("alice"))
    body = {
        "schemas": [services.PATCH],
        "Operations": [
            {"op": "Replace", "path": f"{ENTERPRISE}:department", "value": "Finance"},
            {"op": "Add", "path": f"{ENTERPRISE}:manager", "value": "fiona"},
            {"op": "Replace", "path": 'emails[type eq "work"].value', "value": "alice@n.example"},
            {"op": "Replace", "path": "name.givenName", "value": "Alicia"},
            {"op": "Replace", "path": 'phoneNumbers[type eq "work"].value', "value": "555"},
        ],
    }
    user = await services.update_user("alice", body, store, groups, lifecycle, audit, TEMPLATE, BASE)
    assert user[ENTERPRISE] == {"department": "Finance", "manager": {"value": "fiona"}}
    assert (user["emails"][0]["value"], user["name"]["givenName"]) == ("alice@n.example", "Alicia")
    assert lifecycle.started == [("mover", "alice", "scim")]
    assert store.accounts["alice"].entry.cloud_principal == "persona-alice@p.iam.gserviceaccount.com"


async def test_a_pathless_patch_and_a_remove_are_understood() -> None:
    store, groups, lifecycle, audit = world(account("alice"))
    body = {
        "Operations": [
            {
                "op": "replace",
                "value": {
                    "displayName": "Alice W",
                    "name": {"familyName": "Wong"},
                    ENTERPRISE: {"department": "Sales"},
                    f"{ENTERPRISE}:manager": {"value": "alice"},
                    "title": None,
                },
            },
            {"op": "remove", "path": f"{ENTERPRISE}:manager"},
            {"op": "remove", "path": "active"},
            {"op": "remove", "path": "nickName"},
        ]
    }
    user = await services.update_user("alice", body, store, groups, lifecycle, audit, TEMPLATE, BASE)
    assert (user["displayName"], user["name"]["familyName"], user["title"], user["active"]) == (
        "Alice W",
        "Wong",
        "",
        True,
    )
    assert user[ENTERPRISE] == {"department": "Sales"}
    for bad in ({"Operations": []}, {"Operations": [{"op": "move", "path": "title"}]}, {"Operations": [{"op": "add"}]}):
        with pytest.raises(ScimError):
            await services.update_user("alice", bad, store, groups, lifecycle, audit, TEMPLATE, BASE)


async def test_deactivating_or_deleting_a_user_starts_a_leaver_once() -> None:
    store, groups, lifecycle, audit = world(account("leo"), account("max"))
    off = {"Operations": [{"op": "Replace", "path": "active", "value": "False"}]}
    user = await services.update_user("leo", off, store, groups, lifecycle, audit, TEMPLATE, BASE)
    assert user["active"] is False
    await services.update_user("leo", off, store, groups, lifecycle, audit, TEMPLATE, BASE)
    await services.delete_user("leo", store, lifecycle, audit)
    await services.delete_user("max", store, lifecycle, audit)
    assert lifecycle.started == [("leaver", "leo", "scim"), ("leaver", "max", "scim")]
    with pytest.raises(ScimError):
        await services.get_user("leo", store, groups, BASE)
    back = {"Operations": [{"op": "replace", "value": {"active": True}}]}
    with pytest.raises(ScimError):
        await services.update_user("leo", back, store, groups, lifecycle, audit, TEMPLATE, BASE)


async def test_a_full_replace_rewrites_the_user_and_reactivation_is_a_joiner() -> None:
    store, groups, lifecycle, audit = world(account("leo", user_name="leo@n.example"))
    store.accounts["leo"].entry.active = False
    body = {"userName": "leo@n.example", "displayName": "Leo M", "active": True, ENTERPRISE: {"department": "Sales"}}
    user = await services.replace_user("leo", body, store, groups, lifecycle, audit, TEMPLATE, BASE)
    assert (user["displayName"], user["active"], user[ENTERPRISE]["department"]) == ("Leo M", True, "Sales")
    assert lifecycle.started == [("joiner", "leo", "scim")]
    with pytest.raises(ScimError) as taken:
        await services.replace_user(
            "leo", {**body, "userName": "carol"}, store, groups, lifecycle, audit, TEMPLATE, BASE
        )
    assert taken.value.status == 409


def test_errors_and_user_ids_have_the_scim_shape() -> None:
    assert services.error_body(ScimError(404, "gone")) == {
        "schemas": [services.ERROR],
        "status": "404",
        "detail": "gone",
    }
    assert services.error_body(ScimError(409, "dup", "uniqueness"))["scimType"] == "uniqueness"
    assert services.user_id_for("Jean-Luc.O'Neil@x") == "jean-luc.oneil"
    assert services.parse_filter('userName eq "a\\"b"', services.USER_FILTERS) == ("userName", 'a"b')
    assert services.role_for("Antara Security", {"Antara Security": "security-leads"}) == "security-leads"
    assert services.role_for("managers", {}) == "managers" and services.role_for("Finance Team", {}) == ""


async def test_groups_mirror_antara_roles_and_membership_changes_are_role_changes() -> None:
    store, groups, lifecycle, audit = world(account("alice"))
    listed = await services.list_groups(None, None, None, store, groups, BASE)
    managers = next(group for group in listed["Resources"] if group["id"] == "managers")
    assert managers["members"] == []
    body = {"Operations": [{"op": "Add", "path": "members", "value": [{"value": "alice"}, {"value": "ghost"}]}]}
    group = await services.update_group("managers", body, store, groups, lifecycle, audit, BASE)
    assert [member["value"] for member in group["members"]] == ["alice"]
    assert store.accounts["alice"].entry.groups == ["employees", "managers"]
    assert lifecycle.started == [("mover", "alice", "scim")]
    remove = {"Operations": [{"op": "Remove", "path": 'members[value eq "alice"]'}]}
    await services.update_group("managers", remove, store, groups, lifecycle, audit, BASE)
    assert store.accounts["alice"].entry.groups == ["employees"]
    found = await services.list_groups('displayName eq "Managers"', None, None, store, groups, BASE, False)
    assert found["Resources"][0]["id"] == "managers" and "members" not in found["Resources"][0]
    by_id = await services.list_groups('id eq "employees"', 1, 10, store, groups, BASE)
    assert by_id["totalResults"] == 1
    none = await services.list_groups('externalId eq "nope"', 1, 10, store, groups, BASE)
    assert none["Resources"] == []


async def test_an_unmapped_group_keeps_its_own_members_and_can_be_renamed_and_deleted() -> None:
    store, groups, lifecycle, audit = world(account("alice"), account("bob"))
    created = await services.create_group(
        {"displayName": "Finance Team", "externalId": "e-1", "members": [{"value": "alice"}]},
        store,
        groups,
        lifecycle,
        audit,
        {},
        "g-1",
        BASE,
    )
    assert (created["id"], created["externalId"], [m["value"] for m in created["members"]]) == ("g-1", "e-1", ["alice"])
    with pytest.raises(ScimError) as duplicate:
        await services.create_group({"displayName": "finance team"}, store, groups, lifecycle, audit, {}, "g-2", BASE)
    assert duplicate.value.status == 409
    with pytest.raises(ScimError):
        await services.create_group({}, store, groups, lifecycle, audit, {}, "g-3", BASE)
    patch = {
        "Operations": [
            {"op": "add", "path": "members", "value": {"value": "bob"}},
            {"op": "remove", "path": "members", "value": [{"value": "alice"}]},
            {"op": "replace", "path": "displayName", "value": "Finance"},
            {"op": "replace", "path": "externalId", "value": "e-2"},
            {"op": "replace", "value": {"displayName": "Finance people", "members": [{"value": "alice"}]}},
        ]
    }
    group = await services.update_group("g-1", patch, store, groups, lifecycle, audit, BASE)
    assert (group["displayName"], group["externalId"], [m["value"] for m in group["members"]]) == (
        "Finance people",
        "e-2",
        ["alice", "bob"],
    )
    cleared = await services.update_group(
        "g-1", {"Operations": [{"op": "remove", "path": "members"}]}, store, groups, lifecycle, audit, BASE
    )
    assert cleared["members"] == []
    swapped = await services.update_group(
        "g-1",
        {"Operations": [{"op": "replace", "path": "members", "value": [{"value": "bob"}]}]},
        store,
        groups,
        lifecycle,
        audit,
        BASE,
    )
    assert [m["value"] for m in swapped["members"]] == ["bob"]
    with pytest.raises(ScimError):
        await services.update_group(
            "g-1",
            {"Operations": [{"op": "replace", "path": "owner", "value": "x"}]},
            store,
            groups,
            lifecycle,
            audit,
            BASE,
        )
    replaced = await services.replace_group(
        "g-1", {"displayName": "Fin", "members": [{"value": "alice"}]}, store, groups, lifecycle, audit, BASE
    )
    assert (replaced["displayName"], [m["value"] for m in replaced["members"]]) == ("Fin", ["alice"])
    assert lifecycle.started == []
    await services.delete_group("g-1", groups, audit)
    with pytest.raises(ScimError):
        await services.get_group("g-1", store, groups, BASE)


async def test_a_role_group_created_by_the_idp_maps_to_a_role_and_deleting_it_keeps_roles() -> None:
    store, groups, lifecycle, audit = world(account("alice"), groups=[])
    created = await services.create_group(
        {"displayName": "Antara Managers", "members": [{"value": "alice"}]},
        store,
        groups,
        lifecycle,
        audit,
        {"Antara Managers": "managers"},
        "g-9",
        BASE,
    )
    assert created["members"] == [{"value": "alice", "$ref": f"{BASE}/Users/alice"}]
    assert "managers" in store.accounts["alice"].entry.groups
    unchanged = await services.update_group(
        "g-9", {"Operations": [{"op": "add", "path": "members", "value": []}]}, store, groups, lifecycle, audit, BASE
    )
    assert len(unchanged["members"]) == 1
    await services.delete_group("g-9", groups, audit)
    assert (await groups.get("g-9")).external_id == "" and "managers" in store.accounts["alice"].entry.groups


def test_the_discovery_documents_describe_users_groups_and_bearer_auth() -> None:
    config = services.service_provider_config(BASE)
    assert config["patch"]["supported"] is True and config["authenticationSchemes"][0]["type"] == "oauthbearertoken"
    types = services.resource_types(BASE)
    assert [item["endpoint"] for item in types["Resources"]] == ["/Users", "/Groups"]
    schemas = services.schemas(BASE)
    assert [item["id"] for item in schemas["Resources"]] == [services.USER, ENTERPRISE, services.GROUP]
