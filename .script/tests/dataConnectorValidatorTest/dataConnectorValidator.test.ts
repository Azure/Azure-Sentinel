import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import chai, { expect } from "chai";
import chaiAsPromised from "chai-as-promised";
import { ExitCode } from "../../utils/exitCode";
import { IsValidDataConnectorSchema } from "../../dataConnectorValidator";
import {
  discoverTablesInJsonObject,
  isValidCustomTableSchemas,
} from "../../utils/dataConnectorCheckers/customTableSchemaChecker";

chai.use(chaiAsPromised);

describe("dataConnectorValidator", () => {
  it("should pass when validSyslogDataConnector.json is valid", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validSyslogDataConnector.json");
  });

  it("should pass when validCEFDataConnector.json is valid", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validCEFDataConnector.json");
  });

  it("should pass when validRestApiDataConnector.json is valid", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validRestApiDataConnector.json");
  });

  it("should pass when validAzureFunctionDataConnector.json is valid", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/Agari/validAzureFunctionDataConnector.json");
  });

  // To identify data connector json file with ID and connectivityCriterias,skipping other json files.
  it("should skip .json file when missing ID or connectivityCriterias attributes", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/missingIdAndConnectivityCriteria.json");
  });

    // Skipping json files if exists in Template folder.
    it("should skip .json file if exist under Templates folder", async () => {
      await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/Templates/Connector_REST_API_template.json");
    });

  it("should throw an exception when dataConnectorSchema.json is missing a required property", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/missingPublisherProperty.json", "SchemaError");
  });

  // Skipping as additional banner is no more mandatory.
  // it("should throw an exception when Syslog Data connector is missing a additional requirement banner property", async () => {
  //   await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/missingAdditionalRequirementBanner.json", "SchemaError");
  // });

  it("should throw an exception when DataConnector FileName is having space in file name", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/spaceIn DataConnector FileName.json", "DataConnectorValidationError");
  });

  it("should throw an exception when dataConnectorSchema.json is having space in ID property", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/spaceInDataConnectorId.json", "DataConnectorValidationError");
  });

  it("should throw an exception when dataConnectorSchema.json is having space in Data Type property", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/spaceInDataConnectorDataType.json","DataConnectorValidationError");
  });

  it("should pass when CEF data connector have valid set of permissions", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validCEFConnectorPermissions.json");
  });

  it("should throw an exception when CEF data connector have Invalid set of permissions", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/invalidCEFConnectorPermissions.json","DataConnectorValidationError");
  });

  it("should pass when Syslog data connector have valid set of permissions", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validSyslogConnectorPermissions.json") || await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validSyslogConnectorDataSourcesPermissions.json");
  });

  it("should throw an exception when Syslog data connector have Invalid set of permissions", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/invalidSyslogConnectorPermissions.json","DataConnectorValidationError");
  });

  it("should pass when Azure Function data connector have valid set of permissions", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/Agari/validAzureFunctionConnectorPermissions.json");
  });

  it("should throw an exception when Azure Function data connector have Invalid set of permissions", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/Agari/invalidAzureFunctionConnectorPermissions.json","DataConnectorValidationError");
  });

  it("should pass when validSyslogDataConnector.json is valid", async () => {
    await checkValid(".script/tests/dataConnectorValidatorTest/testFiles/validAzureDiagnosticsDataConnector.json");
  });

  it("should throw an exception when Syslog data connector have Invalid set of permissions", async () => {
    await checkInvalid(".script/tests/dataConnectorValidatorTest/testFiles/invalidAzureDiagnosticsDataConnector.json","DataConnectorValidationError");
  });

  it("should pass customTableSchemaChecker when custom table and columns have meaningful descriptions", () => {
    const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), "sentinel-tbl-test-"));
    try {
      const solDir = path.join(tmpRoot, "Solutions", "Vendor");
      fs.mkdirSync(path.join(solDir, "Data Connectors"), { recursive: true });
      fs.mkdirSync(path.join(solDir, "Package"), { recursive: true });
      const doc = {
        name: "VendorAudit_CL",
        type: "Microsoft.OperationalInsights/workspaces/tables",
        apiVersion: "2022-10-01",
        properties: {
          schema: {
            name: "VendorAudit_CL",
            description: "Vendor audit and sign-in events collected via the polling CCP connector.",
            columns: [
              { name: "TimeGenerated", type: "datetime", description: "The timestamp (UTC) when the event was generated." },
              { name: "EventId", type: "string", description: "Unique identifier for the vendor audit event." },
              { name: "ActorUpn", type: "string", description: "User principal name of the actor." },
            ],
          },
        },
      };
      const srcPath = path.join(solDir, "Data Connectors", "Vendor_tables.json");
      const pkgPath = path.join(solDir, "Package", "mainTemplate.json");
      fs.writeFileSync(srcPath, JSON.stringify(doc, null, 2), "utf8");
      fs.writeFileSync(
        pkgPath,
        JSON.stringify(
          {
            $schema: "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
            contentVersion: "1.0.0.0",
            resources: [doc],
          },
          null,
          2,
        ),
        "utf8",
      );
      const res = isValidCustomTableSchemas(srcPath, doc);
      expect(res.hasCustomTables).to.equal(true);
      expect(res.hasAnyTables).to.equal(true);
    } finally {
      fs.rmSync(tmpRoot, { recursive: true, force: true });
    }
  });

  it("should fail customTableSchemaChecker when declared system-named columns (TimeGenerated, Computer, RawData) lack descriptions", () => {
    const doc = {
      name: "VendorAudit_CL",
      type: "Microsoft.OperationalInsights/workspaces/tables",
      apiVersion: "2022-10-01",
      properties: {
        schema: {
          name: "VendorAudit_CL",
          description: "Vendor audit and sign-in events collected via the polling CCP connector.",
          columns: [
            { name: "TimeGenerated", type: "datetime" },
            { name: "Computer", type: "string", description: "   " },
            { name: "RawData", type: "string", description: "" },
            { name: "EventId", type: "string", description: "Unique identifier for the vendor audit event." },
          ],
        },
      },
    };
    expect(() =>
      isValidCustomTableSchemas("Solutions/Vendor/Data Connectors/Vendor_tables.json", doc),
    ).to.throw(Error, /\[VAL-TBL-02\].*TimeGenerated.*Computer.*RawData/);
  });

  it("should fail customTableSchemaChecker when table or column descriptions are blank, placeholder, or unresolved ARM expressions", () => {
    const doc = {
      name: "VendorAudit_CL",
      type: "Microsoft.OperationalInsights/workspaces/tables",
      apiVersion: "2022-10-01",
      properties: {
        schema: {
          name: "VendorAudit_CL",
          description: "   ",
          columns: [
            { name: "TimeGenerated", type: "datetime" },
            { name: "EventId", type: "string", description: "TODO" },
            { name: "ActorUpn", type: "string", description: "[parameters('actorDesc')]" },
          ],
        },
      },
    };
    expect(() =>
      isValidCustomTableSchemas("Solutions/Vendor/Data Connectors/Vendor_tables.json", doc),
    ).to.throw(Error, /\[VAL-TBL-01\].*\[VAL-TBL-02\]/);
  });

  it("should exempt Microsoft-standard table configuration from customTableSchemaChecker", () => {
    const doc = {
      name: "[concat(parameters('workspace'), '/SecurityEvent')]",
      type: "Microsoft.OperationalInsights/workspaces/tables",
      apiVersion: "2022-10-01",
      properties: {
        plan: "Analytics",
        retentionInDays: 90,
      },
    };
    const discovered = discoverTablesInJsonObject(doc, "Solutions/Standard/Data Connectors/Retention.json");
    expect(discovered.filter(t => t.classification === "custom_log")).to.be.empty;
    expect(discovered.filter(t => t.classification === "microsoft_standard_config").length).to.equal(1);

    const res = isValidCustomTableSchemas("Solutions/Standard/Data Connectors/Retention.json", doc);
    expect(res.hasCustomTables).to.equal(false);
    expect(res.hasAnyTables).to.equal(true);
  });

  function withTableSolution(test: (files: { standalone: string; ccfTable: string; selected: string; pkg: string }) => void): void {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "sentinel-tbl-scope-"));
    try {
      const solution = path.join(root, "Solutions", "Vendor");
      const connectors = path.join(solution, "Data Connectors");
      const ccf = path.join(connectors, "Vendor_CCF");
      fs.mkdirSync(ccf, { recursive: true });
      fs.mkdirSync(path.join(solution, "Data"));
      fs.mkdirSync(path.join(solution, "Package"));
      const standalone = path.join(connectors, "azuredeploy_FunctionApp.json");
      const ccfTable = path.join(ccf, "table_Events.json");
      const selected = path.join(connectors, "Selected.json");
      const pkg = path.join(solution, "Package", "mainTemplate.json");
      const table = (name: string) => ({
        type: "Microsoft.OperationalInsights/workspaces/tables",
        name,
        properties: { schema: {
          name,
          description: `Events ingested into the ${name} custom log table.`,
          columns: [{ name: "EventId", type: "string", description: "Identifier assigned to the ingested event." }],
        } },
      });
      fs.writeFileSync(standalone, JSON.stringify({ resources: [{
        type: "Microsoft.OperationalInsights/workspaces",
        name: "workspace",
        resources: [{ ...table("Standalone_CL"), type: "tables" }],
      }] }));
      fs.writeFileSync(ccfTable, JSON.stringify(table("Packaged_CL")));
      fs.writeFileSync(selected, JSON.stringify({ type: "Microsoft.SecurityInsights/dataConnectorDefinitions" }));
      fs.writeFileSync(path.join(solution, "Data", "Solution_Vendor.json"), JSON.stringify({
        "Data Connectors": ["Data Connectors/Selected.json"],
      }));
      fs.writeFileSync(pkg, JSON.stringify({ resources: [table("Packaged_CL")] }));
      test({ standalone, ccfTable, selected, pkg });
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  }

  it("does not require separately deployed Function App tables in the solution package", () => {
    withTableSolution(({ standalone, ccfTable, pkg }) => {
      expect(isValidCustomTableSchemas(standalone).hasCustomTables).to.equal(true);
      expect(isValidCustomTableSchemas(ccfTable).hasCustomTables).to.equal(true);
      expect(isValidCustomTableSchemas(pkg).hasCustomTables).to.equal(true);
      const template = JSON.parse(fs.readFileSync(standalone, "utf8"));
      template.resources[0].resources[0].properties.schema.description = "TODO";
      fs.writeFileSync(standalone, JSON.stringify(template));
      expect(() => isValidCustomTableSchemas(standalone)).to.throw(/\[VAL-TBL-01\]/);
      expect(() => isValidCustomTableSchemas(pkg)).to.throw(/\[VAL-TBL-01\]/);
    });
  });

  it("rejects a missing package-bound CCF table on both validator entry points", () => {
    withTableSolution(({ ccfTable, pkg }) => {
      fs.writeFileSync(pkg, JSON.stringify({ resources: [] }));
      expect(() => isValidCustomTableSchemas(ccfTable)).to.throw(/\[VAL-TBL-03\].*Packaged_CL.*missing/);
      expect(() => isValidCustomTableSchemas(pkg)).to.throw(/\[VAL-TBL-03\].*Packaged_CL.*missing/);
    });
  });

  it("does not require a package for a standalone table, but does for a CCF table", () => {
    withTableSolution(({ standalone, ccfTable, pkg }) => {
      fs.rmSync(pkg);
      expect(() => isValidCustomTableSchemas(standalone)).not.to.throw();
      expect(() => isValidCustomTableSchemas(ccfTable)).to.throw(/\[VAL-TBL-03\].*missing/);
    });
  });

  it("checks manifest-selected nested tables but ignores same-named standalone definitions", () => {
    withTableSolution(({ standalone, selected, pkg }) => {
      const standaloneTemplate = JSON.parse(fs.readFileSync(standalone, "utf8"));
      standaloneTemplate.resources[0].resources[0].name = "Selected_CL";
      standaloneTemplate.resources[0].resources[0].properties.schema.name = "Selected_CL";
      fs.writeFileSync(standalone, JSON.stringify(standaloneTemplate));
      const selectedTable = {
        type: "Microsoft.OperationalInsights/workspaces/tables",
        name: "Selected_CL",
        properties: { schema: {
          name: "Selected_CL",
          description: "Selected connector event records captured by the service.",
          columns: [{ name: "EventId", type: "string", description: "Identifier assigned to each selected event." }],
        } },
      };
      fs.writeFileSync(selected, JSON.stringify({ resources: [selectedTable] }));
      expect(() => isValidCustomTableSchemas(selected)).to.throw(/\[VAL-TBL-03\].*Selected_CL.*missing/);
      expect(() => isValidCustomTableSchemas(pkg)).to.throw(/\[VAL-TBL-03\].*Selected_CL.*missing/);
      expect(() => isValidCustomTableSchemas(standalone)).not.to.throw();
    });
  });

  async function checkValid(filePath: string): Promise<Chai.PromisedAssertion> {
    let result = await IsValidDataConnectorSchema(filePath);
    expect(result).to.equal(ExitCode.SUCCESS);
  }

  async function checkInvalid(filePath: string, expectedError: string): Promise<Chai.PromisedAssertion> {
    expect(IsValidDataConnectorSchema(filePath)).eventually.rejectedWith(Error).and.have.property("name", expectedError);
  }
});
