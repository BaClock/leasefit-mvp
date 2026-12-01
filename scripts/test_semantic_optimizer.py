"""Tiny synthetic CPU unit tests; these are not the real-ad training experiment."""
import copy
from pathlib import Path
import tempfile
import unittest
import torch
from peft import get_peft_model, LoraConfig, PeftModel, get_peft_model_state_dict, set_peft_model_state_dict
from transformers import Qwen3Config, Qwen3ForCausalLM
from semantic_train import response_loss, adapter_hash


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(7)
        torch.set_num_threads(1)
        self.config = Qwen3Config(vocab_size=32, hidden_size=16, intermediate_size=32, num_hidden_layers=1,
            num_attention_heads=2, num_key_value_heads=1, head_dim=8, max_position_embeddings=32, attention_dropout=0)
        self.base = Qwen3ForCausalLM(self.config).eval()
        self.row = {'ids':[3,4,5,6,7], 'prefix':3, 'response':[6,7]}

    def model(self):
        return get_peft_model(copy.deepcopy(self.base), LoraConfig(task_type='CAUSAL_LM', r=2,
            lora_alpha=4, lora_dropout=0, target_modules=['q_proj','v_proj'])).eval()

    def step(self, model, optimizer):
        optimizer.zero_grad()
        response_loss(model, self.row, 'cpu').backward()
        optimizer.step()

    def test_assistant_only_loss_matches_explicit_causal_alignment(self):
        logits = self.base(torch.tensor([self.row['ids']]), use_cache=False).logits[0,2:4]
        expected = torch.nn.functional.cross_entropy(logits.float(),torch.tensor([6,7]))
        actual = response_loss(self.base,self.row,'cpu')
        self.assertAlmostEqual(float(expected.detach()),float(actual.detach()),places=6)

    def test_optimizer_changes_adapter_and_saved_adapter_reloads(self):
        model = self.model()
        before = adapter_hash(model)
        optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=.001)
        self.step(model,optimizer)
        self.assertNotEqual(before,adapter_hash(model))
        with tempfile.TemporaryDirectory() as root:
            model.save_pretrained(root,safe_serialization=True)
            restored = PeftModel.from_pretrained(copy.deepcopy(self.base),root).eval()
            self.assertEqual(adapter_hash(model),adapter_hash(restored))
            self.assertAlmostEqual(float(response_loss(model,self.row,'cpu').detach()),
                float(response_loss(restored,self.row,'cpu').detach()),places=6)

    def test_restoring_optimizer_and_adapter_matches_uninterrupted_two_steps(self):
        model = self.model()
        optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=.001)
        self.step(model,optimizer)
        state = copy.deepcopy(optimizer.state_dict())
        weights = copy.deepcopy(get_peft_model_state_dict(model))
        self.step(model,optimizer)
        expected = adapter_hash(model)
        resumed = self.model()
        set_peft_model_state_dict(resumed,weights)
        restored_optimizer = torch.optim.AdamW([p for p in resumed.parameters() if p.requires_grad],lr=.001)
        restored_optimizer.load_state_dict(state)
        self.step(resumed,restored_optimizer)
        self.assertEqual(expected,adapter_hash(resumed))


if __name__ == '__main__':
    unittest.main()
