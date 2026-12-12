// Use only inert, local examples. No provider can be selected through JSON.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {loadRecipe} from "@paxarc/basic/recipe";
import {SignalSchema} from "@paxarc/basic/contracts";
import {Statistics} from "@paxarc/basic/pipeline";

const schema = new SignalSchema([{name:"scheduled_batch",kind:"bool"}]);
async function replay(data) {
  const pipeline = loadRecipe(data, {
    volume: {layer:"1",model:new Statistics()},
    schedule: {layer:"1.5",model:{analyze:signals=>signals.scheduled_batch?"normal":"uncertain"}},
    second_opinion: {layer:"3",model:{analyze:()=>"suspicious"}},
  });
  const cases=[];
  for (const [name,requests,scheduled] of [["Scheduled batch",90,true],["Unexpected burst",90,false],["Ordinary activity",4,false]]) {
    const event={requests,failures:0,status:200,route:"*",reason:"normal"};
    const findings=await pipeline.run(event,{schema,values:{scheduled_batch:scheduled}});
    cases.push({name,requests,scheduled,findings});
  }
  return cases;
}

if (process.argv[2]==="--check") {
  const examples=JSON.parse(readFileSync(0,"utf8"));
  assert.equal(examples.length,16);
  for (const {recipe,cases} of examples) assert.deepEqual(await replay(recipe),cases);
  console.log("16 recipes and 48 outcomes matched across Python and Node.");
} else {
  const file=process.argv[2] ?? new URL("../../compat/recipe.json",import.meta.url);
  console.log(JSON.stringify(await replay(JSON.parse(readFileSync(file,"utf8"))),null,2));
}
