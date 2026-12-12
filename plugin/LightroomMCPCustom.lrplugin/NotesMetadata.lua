-- Private fields for notes made while sorting photos. They stay in the catalog: exports,
-- XMP files and keywords never hold them.
return {
    schemaVersion = 1,
    metadataFieldsForPhotos = {
        { id = "mcpNote", title = "MCP Note", dataType = "string", searchable = true, browsable = true },
        { id = "mcpScore", title = "MCP Score", dataType = "string", searchable = true, browsable = true },
    },
}
