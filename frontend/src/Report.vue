<script setup>
import { watchEffect, ref } from 'vue'
import { budgetReport, chart } from './common'
const props = defineProps({ result: Object })
const node = ref()
watchEffect(() => {
  if (node.value && props.result)
    node.value.replaceChildren(budgetReport(props.result.stats), chart(props.result.sizes))
})
</script>
<template><div ref="node" class="report" /></template>
